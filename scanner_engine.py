import csv
import ctypes
import filecmp
import msvcrt
import os
import shutil
import sqlite3
import stat
import tempfile
import time
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event

from PIL import Image

from models_runtime import MODEL_KEY, Classifier, Scores, read_image
from video_runtime import VIDEO_EXTENSIONS, video_frames

EXTENSIONS = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp", ".tiff", ".tif",
              ".gif", ".heic", ".heif", ".avif"}
REPORT_FIELDS = (
    "relative_path", "classification", "falconsai_nsfw", "nudenet_score",
    "nudenet_label", "cached", "copy_status", "output_path", "error",
    "reason", "falconsai_center", "falconsai_middle",
)
READ_ERRORS = (OSError, ValueError, EOFError, SyntaxError,
               Image.DecompressionBombError, Image.DecompressionBombWarning)


@dataclass(frozen=True)
class ScanOptions:
    source: Path
    output: Path
    high: float = 0.85
    review: float = 0.50
    nude: float = 0.60
    limit: int | None = None
    report_only: bool = False
    device: str = "auto"
    media: str = "photos"

    def validate(self):
        if not (0 < self.review < self.high <= 1 and 0.25 <= self.nude <= 1):
            raise ValueError("Използвай 0 < праг за преглед < висок праг ≤ 1 и NudeNet между 0,25 и 1.")
        if self.limit is not None and self.limit < 1:
            raise ValueError("Лимитът трябва да е положително цяло число.")
        if self.device not in {"auto", "cpu", "gpu"}:
            raise ValueError("Невалиден режим за устройство.")
        if self.media not in {"photos", "videos"}:
            raise ValueError("Избери снимки или видеа.")
        if self.media == "videos" and self.report_only:
            raise ValueError("Режимът за видеа копира потвърдените клипове.")

    def classify(self, scores):
        classifier_hit = scores.falconsai >= self.review
        if classifier_hit and scores.nudenet >= self.nude:
            return "NSFW", "both_models"
        if (classifier_hit and scores.falconsai_center >= self.high
                and scores.falconsai_middle >= self.review):
            return "Review", "consistent_falconsai"
        if scores.nudenet >= max(self.high, self.nude):
            return "Review", "strong_nudenet"
        return "Normal", "insufficient_signal"


@dataclass
class ScanSummary:
    output: Path
    media: str
    report: Path | None = None
    found: int = 0
    processed: int = 0
    cached: int = 0
    skipped_links: int = 0
    counts: Counter = field(default_factory=Counter)
    copies: Counter = field(default_factory=Counter)
    cancelled: bool = False
    seconds: float = 0


def is_reparse(info):
    return bool(info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def source_identity(path):
    mount = ctypes.create_unicode_buffer(32768)
    volume = ctypes.create_unicode_buffer(64)
    windows = ctypes.windll.kernel32
    if (windows.GetVolumePathNameW(str(path), mount, len(mount))
            and windows.GetVolumeNameForVolumeMountPointW(mount.value, volume, len(volume))):
        return str(Path(volume.value) / path.relative_to(Path(mount.value))).casefold()
    return str(path).casefold()


def checked_directory(parent, relative):
    for part in relative.parts:
        parent = parent / part
        try:
            parent.mkdir()
        except FileExistsError:
            pass
        info = parent.lstat()
        if is_reparse(info) or not stat.S_ISDIR(info.st_mode):
            raise OSError(f"Изходната подпапка не е обикновена директория: {parent}")
    return parent


def verify_local_file(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if is_reparse(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise OSError(f"Не може да се използва файлът на приложението: {path}")


@contextmanager
def exclusive_scan(metadata):
    lock_path = metadata / "scan.lock"
    verify_local_file(lock_path)
    with lock_path.open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise OSError("Вече се изпълнява сканиране към тази изходна папка.") from error
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def open_cache(metadata, source):
    for name in ("scan.sqlite3", "scan.sqlite3-shm", "scan.sqlite3-wal"):
        verify_local_file(metadata / name)
    database = sqlite3.connect(metadata / "scan.sqlite3", autocommit=True)
    try:
        database.execute("PRAGMA journal_mode=WAL")
        database.execute("PRAGMA synchronous=NORMAL")
        database.execute("CREATE TABLE IF NOT EXISTS session (id INTEGER PRIMARY KEY, source_id TEXT NOT NULL)")
        database.execute("""
            CREATE TABLE IF NOT EXISTS scores (
                path TEXT PRIMARY KEY, size INTEGER NOT NULL, modified INTEGER NOT NULL,
                model_key TEXT NOT NULL, falconsai REAL NOT NULL, nudenet REAL NOT NULL, label TEXT NOT NULL,
                falconsai_center REAL NOT NULL DEFAULT 0, falconsai_middle REAL NOT NULL DEFAULT 0
            )
        """)
        columns = {row[1] for row in database.execute("PRAGMA table_info(scores)")}
        for column, definition in (
            ("falconsai_center", "REAL NOT NULL DEFAULT 0"),
            ("falconsai_middle", "REAL NOT NULL DEFAULT 0"),
        ):
            if column not in columns:
                database.execute(f"ALTER TABLE scores ADD COLUMN {column} {definition}")
        identity = source_identity(source)
        database.execute("INSERT OR IGNORE INTO session VALUES (1, ?)", (identity,))
        saved_source = database.execute("SELECT source_id FROM session WHERE id = 1").fetchone()[0]
        if saved_source != identity:
            raise ValueError("Изходната папка вече е свързана с друг архив. Избери нова изходна папка.")
        return database
    except BaseException:
        database.close()
        raise


def enumerate_media(source, output, extensions, limit, stop, summary, folder_errors):
    def on_error(error):
        folder_errors.append((Path(error.filename).relative_to(source), str(error)))

    paths = []
    for current, directories, files in os.walk(source, onerror=on_error):
        if stop.is_set():
            break
        folder = Path(current)
        kept = []
        for name in sorted(directories, key=str.casefold):
            child = folder / name
            if child == output:
                continue
            try:
                if is_reparse(child.lstat()):
                    summary.skipped_links += 1
                else:
                    kept.append(name)
            except OSError as error:
                on_error(error)
        directories[:] = kept
        for name in sorted(files, key=str.casefold):
            if stop.is_set():
                return paths
            relative = (folder / name).relative_to(source)
            if relative.suffix.lower() in extensions:
                paths.append(relative)
                if len(paths) == limit:
                    return paths
    return paths


def signature(path):
    info = path.lstat()
    if is_reparse(info):
        raise OSError("Пропусната символна връзка или Windows reparse point.")
    if not stat.S_ISREG(info.st_mode):
        raise OSError("Пътят не е обикновен файл.")
    return info.st_size, info.st_mtime_ns


def copy_media(source, output, relative, snapshot, *, classification=None, metadata=None):
    subdirectory = Path(classification) / relative.parent if classification else relative.parent
    directory = checked_directory(output, subdirectory)
    original = source / relative
    pending = None
    target = directory / relative.name
    suffix = 2
    try:
        while True:
            try:
                info = target.lstat()
            except FileNotFoundError:
                if pending is None:
                    if metadata is None:
                        with tempfile.NamedTemporaryFile(
                            dir=directory, prefix=".scanner-copy-", suffix=".tmp", delete=False,
                        ) as stage:
                            pending = Path(stage.name)
                    else:
                        staging_path = metadata / "pending-copy.tmp"
                        verify_local_file(staging_path)
                        pending = staging_path
                    shutil.copy2(original, pending)
                if signature(original) != snapshot:
                    raise OSError("Файлът бе променен по време на копиране. Сканирай отново.")
                # Windows rename publishes the completed copy without overwriting a file.
                try:
                    pending.rename(target)
                except FileExistsError:
                    continue
                return "copied", str(target.relative_to(output))

            if (stat.S_ISREG(info.st_mode) and not is_reparse(info)
                    and info.st_size == snapshot[0] and filecmp.cmp(original, target, shallow=False)):
                if signature(original) != snapshot:
                    raise OSError("Файлът бе променен. Сканирай отново.")
                return "already_present", str(target.relative_to(output))
            target = directory / f"{relative.stem} ({suffix}){relative.suffix}"
            suffix += 1
    finally:
        if pending is not None and pending.exists():
            pending.chmod(stat.S_IWRITE)
            pending.unlink()


def csv_text(value):
    if isinstance(value, str) and (
        value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n"))
    ):
        return "'" + value
    return value


def run_video_scan(source, output, options, stop, progress, classifier_factory):
    summary = ScanSummary(output, options.media)
    started = time.monotonic()
    progress("Търсене на видеа…", 0, 0)
    folder_errors = []
    paths = enumerate_media(source, output, VIDEO_EXTENSIONS, options.limit, stop, summary, folder_errors)
    summary.found = len(paths)
    summary.counts["FolderError"] = len(folder_errors)
    if paths:
        progress("Проверка на видеата…", 0, summary.found)

    model = None
    last_progress = 0.0
    for relative in paths:
        if stop.is_set():
            break
        path = source / relative
        matched = False
        try:
            snapshot = signature(path)
            with closing(video_frames(path, stop)) as frames:
                for frame in frames:
                    if model is None:
                        progress("Зареждане на AI моделите…", summary.processed, summary.found)
                        model = classifier_factory(options.device)
                        progress(model.backend, summary.processed, summary.found)
                    if stop.is_set():
                        break
                    if options.classify(model.predict(frame))[0] == "NSFW":
                        matched = True
                        break
            if stop.is_set():
                break
            if signature(path) != snapshot:
                raise OSError("Видеото бе променено по време на сканиране.")
        except OSError as error:
            if not source.is_dir():
                raise OSError("Дискът с оригиналите е недостъпен. Свържи го отново и продължи.") from error
            summary.counts["Error"] += 1
        else:
            summary.counts["NSFW" if matched else "Normal"] += 1
            if matched:
                try:
                    status, _ = copy_media(source, output, relative, snapshot)
                    summary.copies[status] += 1
                except OSError:
                    summary.copies["copy_error"] += 1

        summary.processed += 1
        now = time.monotonic()
        if now - last_progress >= 0.2 or summary.processed == summary.found:
            progress(model.backend if model else "Проверка на видеата…", summary.processed, summary.found)
            last_progress = now
    summary.cancelled = stop.is_set()
    summary.seconds = time.monotonic() - started
    return summary


def run_scan(options, stop=None, progress=None, classifier_factory=Classifier):
    options.validate()
    stop = stop if stop is not None else Event()
    progress = progress or (lambda message, done, total: None)
    source = options.source.resolve(strict=True)
    output = options.output.resolve()
    if not source.is_dir():
        raise ValueError("Източникът трябва да е папка.")
    if source.is_relative_to(output):
        raise ValueError("Избери изходна папка, различна от източника и неговите родителски папки.")
    output.mkdir(parents=True, exist_ok=True)
    if options.media == "videos":
        return run_video_scan(source, output, options, stop, progress, classifier_factory)

    metadata = checked_directory(output, Path("_scanner"))
    summary = ScanSummary(output, options.media, metadata / "results-partial.csv")
    started = time.monotonic()
    with exclusive_scan(metadata), closing(open_cache(metadata, source)) as database:
        progress("Търсене на снимки…", 0, 0)
        folder_errors = []
        paths = enumerate_media(source, output, EXTENSIONS, options.limit, stop, summary, folder_errors)
        summary.found = len(paths)
        summary.counts["FolderError"] = len(folder_errors)
        temporary_report = metadata / "results.tmp"
        final_report = metadata / "results.csv"
        verify_local_file(temporary_report)
        verify_local_file(summary.report)
        verify_local_file(final_report)
        abandoned_copy = metadata / "pending-copy.tmp"
        verify_local_file(abandoned_copy)
        if abandoned_copy.exists():
            abandoned_copy.chmod(stat.S_IWRITE)
            abandoned_copy.unlink()
        model = None
        backend = "Запазени оценки"
        last_progress = 0.0
        with temporary_report.open("w", encoding="utf-8-sig", newline="") as report:
            writer = csv.DictWriter(report, fieldnames=REPORT_FIELDS, delimiter=";")
            writer.writeheader()
            for relative, error in folder_errors:
                writer.writerow({"relative_path": csv_text(str(relative)), "classification": "FolderError",
                                 "error": csv_text(error)})
            try:
                for relative in paths:
                    if stop.is_set():
                        break
                    path = source / relative
                    row = {"relative_path": str(relative), "classification": "Error"}
                    try:
                        snapshot = signature(path)
                        saved = database.execute("""
                            SELECT falconsai, nudenet, label, falconsai_center, falconsai_middle
                            FROM scores
                            WHERE path = ? AND size = ? AND modified = ? AND model_key = ?
                        """, (str(relative), *snapshot, MODEL_KEY)).fetchone()
                        image = None if saved else read_image(path)
                    except READ_ERRORS as error:
                        if not source.is_dir():
                            raise OSError("Дискът с оригиналите е недостъпен. Свържи го отново и продължи.") from error
                        row["error"] = str(error)
                    else:
                        if saved:
                            scores = Scores(*saved)
                            summary.cached += 1
                        else:
                            if model is None:
                                progress("Зареждане на AI моделите…", summary.processed, summary.found)
                                model = classifier_factory(options.device)
                                backend = model.backend
                            scores = model.predict(image)
                        try:
                            if signature(path) != snapshot:
                                raise OSError("Снимката бе променена по време на сканиране. Сканирай отново.")
                            if not saved:
                                database.execute("""
                                    INSERT OR REPLACE INTO scores (
                                        path, size, modified, model_key, falconsai, nudenet, label,
                                        falconsai_center, falconsai_middle
                                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """, (
                                    str(relative), *snapshot, MODEL_KEY, scores.falconsai,
                                    scores.nudenet, scores.nudenet_label, scores.falconsai_center,
                                    scores.falconsai_middle,
                                ))
                            classification, reason = options.classify(scores)
                            row.update(
                                classification=classification, reason=reason, cached=int(bool(saved)),
                                falconsai_nsfw=round(scores.falconsai, 6),
                                nudenet_score=round(scores.nudenet, 6), nudenet_label=scores.nudenet_label,
                                falconsai_center=round(scores.falconsai_center, 6),
                                falconsai_middle=round(scores.falconsai_middle, 6),
                            )
                            if not options.report_only and classification in {"NSFW", "Review"}:
                                row["copy_status"], row["output_path"] = copy_media(
                                    source, output, relative, snapshot,
                                    classification=classification, metadata=metadata,
                                )
                        except OSError as error:
                            row["error"] = str(error)
                            if row["classification"] != "Error":
                                row["copy_status"] = "copy_error"
                    summary.counts[row["classification"]] += 1
                    if row.get("copy_status"):
                        summary.copies[row["copy_status"]] += 1
                    writer.writerow({key: csv_text(value) for key, value in row.items()})
                    summary.processed += 1
                    now = time.monotonic()
                    if now - last_progress >= 0.2 or summary.processed == summary.found:
                        progress(backend, summary.processed, summary.found)
                        last_progress = now
                summary.cancelled = stop.is_set()
                if not summary.cancelled:
                    summary.report = final_report
            finally:
                report.close()
                temporary_report.replace(summary.report)
    summary.seconds = time.monotonic() - started
    return summary
