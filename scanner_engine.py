import csv
import ctypes
import filecmp
import hashlib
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

from duplicates import DuplicateIndex
from report import html_report
from models_runtime import MODEL_KEY, Classifier, Scores, gif_frames, read_image
from video_runtime import VIDEO_EXTENSIONS, VIDEO_INTERVALS, video_frames, distinct_frames

from config import CONFIG, RULES, THRESHOLDS, extensions

EXTENSIONS = extensions("images")
REPORT_FIELDS = (
    "relative_path", "classification", "falconsai_nsfw", "nudenet_score",
    "nudenet_label", "cached", "duplicate_of", "copy_status", "output_path", "error",
    "size_bytes", "modified_ms", "marked_safe", "reason", "detected_seconds", "falconsai_center", "falconsai_middle",
)
READ_ERRORS = (OSError, ValueError, EOFError, SyntaxError,
               Image.DecompressionBombError, Image.DecompressionBombWarning)


@dataclass(frozen=True)
class ScanOptions:
    source: Path
    output: Path
    high: float = THRESHOLDS["high"]
    review: float = THRESHOLDS["review"]
    nude: float = THRESHOLDS["nude"]
    limit: int | None = None
    report_only: bool = False
    device: str = "auto"
    media: str = "photos"
    video_mode: str = "balanced"
    exclude: tuple[str, ...] = ()

    threads: int = 0
    dropped: frozenset[Path] | None = None
    retry: frozenset[Path] | None = None
    safe_keys: frozenset[str] = frozenset()

    def validate(self):
        if not 0 <= self.threads <= 6:
            raise ValueError("Use 1 to 6 CPU threads or 0 for automatic.")
        if not (0 < self.review < self.high <= 1 and 0.25 <= self.nude <= 1):
            raise ValueError("Use 0 < review threshold < high threshold ≤ 1, and NudeNet between 0.25 and 1.")
        if self.limit is not None and self.limit < 1:
            raise ValueError("The file limit must be a positive integer.")
        if self.device not in {"auto", "cpu", "gpu"}:
            raise ValueError("Invalid device mode.")
        if self.media not in {"photos", "videos"}:
            raise ValueError("Choose images or videos.")
        if self.video_mode not in VIDEO_INTERVALS:
            raise ValueError("Invalid video sampling mode.")

    def classify(self, scores):
        for rule in RULES:
            if all(getattr(scores, field) >= getattr(self, threshold)
                   for field, keys in rule["minimum"].items() for threshold in keys):
                return rule["category"], rule["reason"]
        raise ValueError("No matching classification rule.")


@dataclass
class ScanSummary:
    output: Path
    media: str
    report: Path | None = None
    html: Path | None = None
    html_error: str = ""
    found: int = 0
    processed: int = 0
    cached: int = 0
    duplicates: int = 0
    failed: list[Path] = field(default_factory=list)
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
            raise OSError(f"The output subfolder is not a regular directory: {parent}")
    return parent


def verify_local_file(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if is_reparse(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise OSError(f"Cannot use the application file: {path}")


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
            raise OSError("A scan is already running for this output folder.") from error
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
            ("detected_seconds", "REAL"),
            ("falconsai_center", "REAL NOT NULL DEFAULT 0"),
            ("falconsai_middle", "REAL NOT NULL DEFAULT 0"),
        ):
            if column not in columns:
                database.execute(f"ALTER TABLE scores ADD COLUMN {column} {definition}")
        identity = source_identity(source)
        database.execute("INSERT OR IGNORE INTO session VALUES (1, ?)", (identity,))
        saved_source = database.execute("SELECT source_id FROM session WHERE id = 1").fetchone()[0]
        if saved_source != identity:
            raise ValueError("The output folder is already associated with another archive. Choose a new output folder.")
        return database
    except BaseException:
        database.close()
        raise


def enumerate_media(source, output, extensions, limit, stop, summary, folder_errors, exclude=(), retry=None, dropped=None):
    ancestors = {parent for item in dropped or () for parent in item.parents}

    def included(path):
        return dropped is None or path in dropped or any(parent in dropped for parent in path.parents)

    excluded = {item.strip().replace("\\", "/").strip("/").casefold() for item in exclude}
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
            relative = child.relative_to(source)
            if relative not in ancestors and not included(relative):
                continue
            if (child == output or name.casefold() in excluded
                    or child.relative_to(source).as_posix().casefold() in excluded):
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
            if relative.suffix.lower() in extensions and included(relative) and (retry is None or relative in retry):
                paths.append(relative)
                if len(paths) == limit:
                    return paths
    return paths


def safe_key(path, snapshot):
    # Reuse the score cache identity without rereading video contents.
    key = repr((os.path.normcase(str(path.resolve())), *snapshot))
    return hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()


def signature(path):
    info = path.lstat()
    if is_reparse(info):
        raise OSError("Skipped symbolic link or Windows reparse point.")
    if not stat.S_ISREG(info.st_mode):
        raise OSError("The path is not a regular file.")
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
                    raise OSError("The file changed during copying. Scan again.")
                # Windows rename publishes the completed copy without overwriting a file.
                try:
                    pending.rename(target)
                except FileExistsError:
                    continue
                return "copied", str(target.relative_to(output))

            if (stat.S_ISREG(info.st_mode) and not is_reparse(info)
                    and info.st_size == snapshot[0] and filecmp.cmp(original, target, shallow=False)):
                if signature(original) != snapshot:
                    raise OSError("The file changed. Scan again.")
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


def strongest_frame(frames, model, options, stop):
    best = None
    rank = {"Normal": 0, "Review": 1, "NSFW": 2}
    with closing(distinct_frames(frames)) as samples:
        for frame in samples:
            if stop.is_set():
                return None
            scores = model.predict(frame, options)
            category, _ = options.classify(scores)
            key = (rank[category], scores.falconsai * scores.nudenet)
            if best is None or key > best[0]:
                best = (key, scores, frame.info.get("seconds") if category != "Normal" else None)
            if category == "NSFW":
                break
    if stop.is_set():
        return None
    if best is None:
        raise OSError("No readable frames.")
    return best[1:]


def run_scan(options, stop=None, progress=None, classifier_factory=Classifier, on_flag=None):
    options.validate()
    stop = stop if stop is not None else Event()
    progress = progress or (lambda message, done, total: None)
    source = options.source.resolve(strict=True)
    output = options.output.resolve()
    if not source.is_dir():
        raise ValueError("The source must be a folder.")
    if source.is_relative_to(output):
        raise ValueError("Choose an output folder different from the source and its parent folders.")
    output.mkdir(parents=True, exist_ok=True)
    video = options.media == "videos"
    duplicates = DuplicateIndex(signature, stop)
    report_name = "videos" if video else "results"
    if options.retry is not None:
        report_name += "-retry"
    kind = "videos" if video else "images"
    # Early exit and selection of the strongest frame depend on thresholds.
    sequence_key = f"{MODEL_KEY}/{CONFIG['intervals']}/{CONFIG['sceneDifference']}/{RULES}/{options.high}/{options.review}/{options.nude}"

    sequence_key = hashlib.sha256(sequence_key.encode()).hexdigest()
    metadata = checked_directory(output, Path("_scanner"))
    summary = ScanSummary(output, options.media, metadata / f"{report_name}-partial.csv")
    started = time.monotonic()
    with exclusive_scan(metadata), closing(open_cache(metadata, source)) as database:
        progress(f"Finding {kind}…", 0, 0)
        folder_errors = []
        paths = enumerate_media(source, output, VIDEO_EXTENSIONS if video else EXTENSIONS, options.limit, stop, summary, folder_errors, options.exclude, options.retry, options.dropped)
        summary.found = len(paths)
        summary.counts["FolderError"] = len(folder_errors)
        temporary_report = metadata / "results.tmp"
        final_report = metadata / f"{report_name}.csv"
        verify_local_file(temporary_report)
        verify_local_file(summary.report)
        verify_local_file(final_report)
        abandoned_copy = metadata / "pending-copy.tmp"
        verify_local_file(abandoned_copy)
        if abandoned_copy.exists():
            abandoned_copy.chmod(stat.S_IWRITE)
            abandoned_copy.unlink()
        model = None
        backend = "Saved scores"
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
                    detected = None
                    row = {"relative_path": str(relative), "classification": "Error"}
                    try:
                        gif = relative.suffix.lower() == ".gif"
                        model_key = MODEL_KEY
                        if video:
                            model_key = f"{sequence_key}/timestamp-v1/{options.video_mode}"
                        elif gif:
                            model_key = f"{sequence_key}/gif"
                        partial_key = model_key if video or gif else f"{sequence_key}/still"
                        snapshot = signature(path)
                        row.update(size_bytes=snapshot[0], modified_ms=snapshot[1] // 1_000_000)
                        kind = "video" if video else "gif" if gif else "image"
                        digest, original = duplicates.lookup(path, snapshot, kind)
                        if stop.is_set():
                            break
                        saved = database.execute("""
                            SELECT falconsai, nudenet, label, falconsai_center, falconsai_middle, detected_seconds
                            FROM scores
                            WHERE path = ? AND size = ? AND modified = ? AND model_key IN (?, ?)
                        """, (str(relative), *snapshot, model_key, partial_key)).fetchone()
                        image = None if original or saved or video or gif else read_image(path)
                    except READ_ERRORS as error:
                        if not source.is_dir():
                            raise OSError("The source drive is unavailable. Reconnect it and resume.") from error
                        row["error"] = str(error)
                    else:
                        if original:
                            original_path, scores, detected = original
                            row["duplicate_of"] = str(original_path)
                        elif saved:
                            scores = Scores(*saved[:5])
                            detected = saved[5]
                            summary.cached += 1
                        else:
                            if model is None:
                                progress("Loading AI models…", summary.processed, summary.found)
                                model = (classifier_factory(options.device, threads=options.threads)
                                         if options.threads else classifier_factory(options.device))
                                backend = model.backend
                            if video or gif:
                                frames = video_frames(path, stop, options.video_mode) if video else gif_frames(path, stop)
                                try:
                                    match = strongest_frame(frames, model, options, stop)
                                    if match is None:
                                        break
                                    scores, detected = match
                                except READ_ERRORS as error:
                                    if not source.is_dir():
                                        raise OSError("The source drive is unavailable. Reconnect it and resume.") from error
                                    row["error"] = str(error)
                                    scores = None
                                if stop.is_set():
                                    break
                            else:
                                scores = model.predict(image, options)
                        try:
                            if scores is None:
                                raise OSError(row["error"])
                            if signature(path) != snapshot:
                                raise OSError("The file changed during scanning. Scan again.")
                            if original:
                                summary.duplicates += 1
                            else:
                                duplicates.remember(path, snapshot, kind, digest, (relative, scores, detected))
                            if not saved or original:
                                if scores.falconsai_middle < 0:
                                    model_key = partial_key
                                database.execute("""
                                    INSERT OR REPLACE INTO scores (
                                        path, size, modified, model_key, falconsai, nudenet, label,
                                        falconsai_center, falconsai_middle, detected_seconds
                                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """, (
                                    str(relative), *snapshot, model_key, scores.falconsai,
                                    scores.nudenet, scores.nudenet_label, scores.falconsai_center,
                                    scores.falconsai_middle, detected,
                                ))
                            classification, reason = options.classify(scores)
                            row.update(
                                classification=classification, reason=reason, cached=int(bool(saved) and not original),
                                detected_seconds=detected,
                                falconsai_nsfw=round(scores.falconsai, 6),
                                nudenet_score=round(scores.nudenet, 6), nudenet_label=scores.nudenet_label,
                                falconsai_center=round(scores.falconsai_center, 6) if scores.falconsai_center >= 0 else None,
                                falconsai_middle=round(scores.falconsai_middle, 6) if scores.falconsai_middle >= 0 else None,
                            )
                            safe = bool(options.safe_keys) and classification in {"Review", "NSFW"} and safe_key(path, snapshot) in options.safe_keys
                            row["marked_safe"] = int(safe)
                            if on_flag and classification in {"Review", "NSFW"}:
                                on_flag(path, relative, snapshot, classification, reason, detected, scores)
                            should_copy = classification == "NSFW" or (not video and classification == "Review")
                            if not options.report_only and should_copy and not safe:
                                row["copy_status"], row["output_path"] = copy_media(
                                    source, output, relative, snapshot,
                                    classification=None if video else classification, metadata=metadata,
                                )
                        except OSError as error:
                            row["error"] = str(error)
                            if row["classification"] != "Error":
                                row["copy_status"] = "copy_error"
                    if row["classification"] == "Error" or row.get("copy_status") == "copy_error":
                        summary.failed.append(relative)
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
        try:
            verify_local_file(summary.report.with_suffix(".html"))
            summary.html = html_report(summary.report)
        except (OSError, ValueError, csv.Error) as error:
            summary.html_error = str(error)
    summary.seconds = time.monotonic() - started
    return summary
