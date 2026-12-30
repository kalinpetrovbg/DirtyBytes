import csv
import json
import threading
import time
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / ".packages"), str(ROOT)]

from PIL import Image

from models_runtime import Scores, Classifier
from scanner_engine import ScanOptions, exclusive_scan, run_scan, source_identity
from video_runtime import video_frames, preview_frames


class FixtureClassifier:
    backend = "Test scores"

    def __init__(self, _):
        self.calls = 0

    def predict(self, image, options):
        self.calls += 1
        marker = image.getpixel((0, 0))[0]
        return {
            1: Scores(0.95, 0.75),
            2: Scores(0.60, 0.10, falconsai_center=0.90, falconsai_middle=0.60),
            3: Scores(0.05, 0.10),
            4: Scores(0.60, 0.65),
        }[marker]


def write_video(path, colors, rotation=0):
    import av

    with av.open(str(path), mode="w") as container:
        stream = container.add_stream("mpeg4", rate=4, width=64, height=48, pix_fmt="yuv420p")
        if rotation:
            stream.set_display_rotation(rotation)
        for color in colors:
            frame = av.VideoFrame.from_image(Image.new("RGB", (64, 48), color))
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def rows_from(summary):
    with summary.report.open(encoding="utf-8-sig", newline="") as handle:
        return {row["relative_path"]: row for row in csv.DictReader(handle, delimiter=";")}


class ScannerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name) / "Архив"
        self.source.mkdir()
        self.output = self.source / "Резултати"
        self.model = FixtureClassifier("cpu")

    def photo(self, name, marker):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (32, 32), (marker, 0, 0)).save(path)
        return path

    def scan(self, **kwargs):
        return run_scan(
            ScanOptions(self.source, self.output, **kwargs.pop("options", {})),
            classifier_factory=lambda _: self.model,
            **kwargs,
        )

    def test_exact_duplicates_keep_original_paths_and_skip_prediction(self):
        image = self.photo("a.png", 1)
        (self.source / "b.png").write_bytes(image.read_bytes())
        (self.source / "c.png").write_bytes(image.read_bytes())
        result = self.scan()
        rows = rows_from(result)
        self.assertEqual((self.model.calls, result.duplicates, result.processed), (1, 2, 3))
        self.assertEqual(rows["a.png"]["duplicate_of"], "")
        for name in ("b.png", "c.png"):
            self.assertEqual(rows[name]["duplicate_of"], "a.png")
            self.assertEqual((self.output / rows[name]["output_path"]).read_bytes(), image.read_bytes())
        self.assertEqual(self.scan().duplicates, 2)
        self.assertEqual(self.model.calls, 1)

    def test_equal_size_different_bytes_are_scanned(self):
        first = self.photo("a.bmp", 1)
        second = self.photo("b.bmp", 3)
        self.assertEqual(first.stat().st_size, second.stat().st_size)
        result = self.scan()
        self.assertEqual((self.model.calls, result.duplicates), (2, 0))
        self.assertEqual(rows_from(result)["b.bmp"]["classification"], "Normal")

    def test_duplicate_video_retains_timestamp(self):
        path = self.source / "first.mp4"
        write_video(path, [(0, 0, 0)] * 8)
        (self.source / "second.mp4").write_bytes(path.read_bytes())
        with patch.object(self.model, "predict", return_value=Scores(.9, .8)) as predict:
            result = self.scan(options={"media": "videos", "report_only": True})
            self.assertEqual((result.duplicates, predict.call_count), (1, 1))
            self.assertEqual(float(rows_from(result)["second.mp4"]["detected_seconds"]), 0)

    def test_preview_copy_resume_and_nested_destination(self):
        first = self.photo("a/еднакво.png", 1)
        second = self.photo("b/еднакво.png", 2)
        self.photo("c/обикновена.png", 3)
        broken = self.source / "z" / "d.jpg"
        broken.parent.mkdir()
        broken.write_bytes(b"broken image")
        (self.source / "ignored.txt").write_text("text")
        preview = self.scan(options={"limit": 2, "report_only": True})
        self.assertEqual(preview.processed, 2)
        self.assertFalse((self.output / "NSFW").exists())

        conflict = self.output / "NSFW" / "a" / first.name
        conflict.parent.mkdir(parents=True)
        conflict.write_bytes(b"existing file")
        full = self.scan()
        self.assertEqual((full.processed, full.cached, self.model.calls), (4, 2, 3))
        self.assertEqual(full.copies["copied"], 2)
        self.assertEqual(conflict.read_bytes(), b"existing file")
        rows = rows_from(full)
        self.assertEqual(rows["z\\d.jpg"]["classification"], "Error")
        self.assertEqual(rows["c\\обикновена.png"]["classification"], "Normal")
        self.assertEqual((self.output / rows["a\\еднакво.png"]["output_path"]).read_bytes(), first.read_bytes())
        self.assertEqual((self.output / "Review" / "b" / second.name).read_bytes(), second.read_bytes())
        repeated = self.scan()
        self.assertEqual((repeated.processed, repeated.cached, self.model.calls), (4, 3, 3))
        self.assertEqual(repeated.copies["already_present"], 2)

        modified = first.stat().st_mtime_ns + 2_000_000_000
        self.photo("a/еднакво.png", 4)
        os.utime(first, ns=(modified, modified))
        result = self.scan()
        self.assertEqual(result.cached, 2)
        self.assertEqual(self.model.calls, 4)
        self.assertTrue((self.output / "NSFW" / "a" / "еднакво (3).png").is_file())

    def test_interrupted_scan_reuses_scores_and_keeps_full_report(self):
        self.photo("a.png", 1)
        self.photo("b.png", 2)
        complete = self.scan(options={"limit": 1, "report_only": True})
        original_report = complete.report.read_bytes()
        stop = Event()

        def progress(message, done, total):
            if done == 1:
                stop.set()

        interrupted = self.scan(stop=stop, progress=progress)
        self.assertTrue(interrupted.cancelled)
        self.assertEqual(interrupted.report.name, "results-partial.csv")
        self.assertEqual(interrupted.processed, 1)
        self.assertEqual(complete.report.read_bytes(), original_report)
        resumed = self.scan()
        self.assertEqual((resumed.processed, resumed.cached, self.model.calls), (2, 1, 2))

    def test_rejects_output_ancestor_and_concurrent_writer(self):
        with self.assertRaises(ValueError):
            run_scan(ScanOptions(self.source, self.source.parent))
        self.scan()
        with exclusive_scan(self.output / "_scanner"):
            with self.assertRaisesRegex(OSError, "already running"):
                self.scan()

    def test_source_identity_uses_volume_and_folder(self):
        windows = unittest.mock.Mock()

        def mount(path, buffer, count):
            buffer.value = str(Path(path).anchor)
            return 1

        def volume(path, buffer, count):
            buffer.value = "\\\\?\\Volume{11111111-1111-1111-1111-111111111111}\\"
            return 1

        windows.GetVolumePathNameW.side_effect = mount
        windows.GetVolumeNameForVolumeMountPointW.side_effect = volume
        with patch("scanner_engine.ctypes.windll.kernel32", windows):
            self.assertEqual(source_identity(Path("E:/Photos")), source_identity(Path("F:/Photos")))
            self.assertNotEqual(source_identity(Path("E:/Photos")), source_identity(Path("F:/Other")))

    def test_csv_filename_cannot_be_formula(self):
        self.photo("=sample.png", 1)
        result = self.scan(options={"report_only": True})
        row = rows_from(result)["'=sample.png"]
        self.assertEqual(row["classification"], "NSFW")

    def test_nsfw_requires_confirmation_and_consistent_signals_go_to_review(self):
        options = ScanOptions(self.source, self.output)
        self.assertEqual(options.classify(Scores(0.99, 0)), ("Normal", "insufficient_signal"))
        self.assertEqual(options.classify(Scores(0.92, 0.70)), ("NSFW", "both_models"))
        self.assertEqual(options.classify(Scores(0.81, 0, "", 0.96, 0.95)),
                         ("Review", "consistent_falconsai"))
        self.assertEqual(options.classify(Scores(0.002, 0.90)), ("Review", "strong_nudenet"))
        self.assertEqual(options.classify(Scores(0.002, 0.65)), ("Normal", "insufficient_signal"))

    def test_old_cache_is_migrated_and_scores_are_refreshed(self):
        photo = self.photo("sample.png", 1)
        metadata = self.output / "_scanner"
        metadata.mkdir(parents=True)
        with sqlite3.connect(metadata / "scan.sqlite3") as database:
            database.execute("""
                CREATE TABLE scores (
                    path TEXT PRIMARY KEY, size INTEGER NOT NULL, modified INTEGER NOT NULL,
                    model_key TEXT NOT NULL, falconsai REAL NOT NULL, nudenet REAL NOT NULL, label TEXT NOT NULL
                )
            """)
            info = photo.stat()
            database.execute("INSERT INTO scores VALUES (?, ?, ?, ?, ?, ?, ?)", (
                photo.name, info.st_size, info.st_mtime_ns, "1/old-models", 0.01, 0, "",
            ))
        database.close()
        result = self.scan(options={"report_only": True})
        self.assertEqual((result.cached, self.model.calls), (0, 1))
        self.assertEqual(rows_from(result)["sample.png"]["classification"], "NSFW")
        self.assertEqual(self.scan(options={"report_only": True}).cached, 1)

    def test_video_mode_copies_only_confirmed_clips_and_skips_photos(self):
        self.photo("ignore.png", 1)
        originals = self.source / "Телефон"
        originals.mkdir()
        confirmed = originals / "hit.MP4"
        review = originals / "review.mov"
        broken = originals / "broken.mp4"
        blue, red, green = (0, 0, 255), (255, 0, 0), (0, 255, 0)
        write_video(confirmed, [blue] * 12 + [red] + [blue] * 13, rotation=90)
        write_video(review, [green] * 2)
        broken.write_bytes(b"invalid video")

        frames = list(video_frames(confirmed, Event()))
        self.assertEqual(len(frames), 5)
        self.assertTrue(all(frame.size == (48, 64) for frame in frames))
        self.assertGreater(frames[1].getpixel((0, 0))[0], 220)
        self.assertGreater(frames[2].getpixel((0, 0))[2], 220)

        class VideoClassifier:
            backend = "Test scores"

            def predict(self, image, options):
                red_value, green_value, _ = image.getpixel((0, 0))
                if red_value > 220:
                    return Scores(0.95, 0.75)
                if green_value > 220:
                    return Scores(0.65, 0.05, falconsai_center=0.90, falconsai_middle=0.70)
                return Scores(0.05, 0.1)

        options = ScanOptions(self.source, self.output, media="videos")
        result = run_scan(options, classifier_factory=lambda _: VideoClassifier())
        target = self.output / "Телефон" / "hit.MP4"
        self.assertEqual(result.report.name, "videos.csv")
        hit = str(confirmed.relative_to(self.source))
        self.assertEqual(float(rows_from(result)[hit]["detected_seconds"]), 3)
        frame = next(preview_frames(confirmed, Event(), 3))
        self.assertGreater(frame.getpixel((0, 0))[0], 220)
        self.assertAlmostEqual(frame.info["seconds"], 3)
        rows = rows_from(result)
        self.assertEqual(rows[str(review.relative_to(self.source))]["classification"], "Review")
        self.assertTrue(rows[str(broken.relative_to(self.source))]["error"])
        self.assertEqual(result.counts["Review"], 1)
        self.assertEqual((result.found, result.processed), (3, 3))
        self.assertEqual((result.counts["NSFW"], result.counts["Error"]), (1, 1))
        self.assertEqual(result.copies["copied"], 1)
        self.assertEqual(target.read_bytes(), confirmed.read_bytes())
        self.assertEqual(list(self.output.rglob("*.MP4")), [target])
        self.assertFalse((self.output / review.relative_to(self.source)).exists())

        photo = self.scan(options={"report_only": True})
        self.assertEqual(photo.processed, 1)
        saved_report = photo.report.read_bytes()
        repeat = run_scan(options, classifier_factory=lambda _: VideoClassifier())
        self.assertEqual(repeat.cached, 2)
        self.assertEqual(float(rows_from(repeat)[hit]["detected_seconds"]), 3)
        self.assertEqual(repeat.copies["copied"], 0)
        self.assertEqual(repeat.copies["already_present"], 1)
        self.assertEqual(photo.report.read_bytes(), saved_report)

    def test_stopping_video_during_prediction_keeps_partial_report(self):
        write_video(self.source / "stop.mp4", [(255, 0, 0)])
        stop = Event()

        class StopAfterFrame:
            backend = "Test scores"

            def predict(self, _, options):
                stop.set()
                return Scores(0.95, 0.75)

        result = run_scan(ScanOptions(self.source, self.output, media="videos"),
                          stop=stop, classifier_factory=lambda _: StopAfterFrame())
        self.assertTrue(result.cancelled)
        self.assertEqual(result.processed, 0)
        self.assertEqual(result.report.name, "videos-partial.csv")
        self.assertEqual(rows_from(result), {})
        self.assertFalse((self.output / "stop.mp4").exists())

    def test_video_cache_and_report_only(self):
        path = self.source / "movie.mp4"
        write_video(path, [(0, 0, 0)] * 8)
        settings = {"media": "videos", "report_only": True}
        with patch.object(self.model, "predict", return_value=Scores(0.7, 0.7)):
            first = self.scan(options=settings)
            self.assertEqual(first.counts["NSFW"], 1)
            self.assertFalse((self.output / path.name).exists())
            self.assertEqual(self.scan(options=settings).cached, 1)
            settings["video_mode"] = "deep"
            self.assertEqual(self.scan(options=settings).cached, 0)
            settings["nude"] = 0.8
            result = self.scan(options=settings)
            self.assertEqual((result.cached, result.counts["Normal"]), (0, 1))
            modified = path.stat().st_mtime_ns + 2_000_000_000
            os.utime(path, ns=(modified, modified))
            self.assertEqual(self.scan(options=settings).cached, 0)

    def test_shared_classification_cases(self):
        image = Image.new("RGB", (32, 32))
        for case in json.loads((ROOT / "classification_cases.json").read_text()):
            options = ScanOptions(self.source, self.output, **case.get("options", {}))
            model = Classifier.__new__(Classifier)
            f, n = case["f"], case["n"]
            model.falcons_score = unittest.mock.Mock(side_effect=f)
            model.nude_score = unittest.mock.Mock(side_effect=[(v, "") for v in n])
            full = Scores(f[0], max(n), "", f[1], f[2])
            self.assertEqual(options.classify(full), tuple(case["expected"]))
            self.assertEqual(options.classify(model.predict(image, options)), options.classify(full))
            self.assertEqual(model.falcons_score.call_count + model.nude_score.call_count, case["calls"])

    def test_partial_scores_rechecked_on_threshold_change(self):
        self.photo("still.png", 1)
        with patch.object(self.model, "predict", side_effect=[Scores(.6, .6, "", -1, -1), Scores(.6, .7, "", .9, .8)]):
            first = self.scan()
            self.assertEqual(rows_from(first)["still.png"]["falconsai_center"], "")
            self.assertEqual(self.scan().cached, 1)
            changed = self.scan(options={"nude": .8})
            self.assertEqual((changed.cached, changed.counts["Review"]), (0, 1))

    def test_pause_resume_and_stop(self):
        from desktop import ScanControl
        for action in ("resume", "set"):
            gate = ScanControl()
            gate.pause()
            result = []
            worker = threading.Thread(target=lambda: result.append(gate.is_set()), daemon=True)
            worker.start()
            elapsed = gate.elapsed()
            worker.join(.03)
            self.assertEqual(gate.elapsed(), elapsed)
            self.assertTrue(worker.is_alive())
            getattr(gate, action)()
            worker.join(2)
            self.assertEqual(result, [action == "set"])

    @unittest.skipUnless(sys.platform == "win32", "Windows UI")
    def test_desktop_preview(self):
        import tkinter as tk
        from desktop import Desktop
        from review import Review
        from scanner_engine import signature
        root = tk.Tk()
        self.addCleanup(root.destroy)
        desktop = Desktop(root)
        selected = self.photo("space here.png", 3)
        self.assertEqual(desktop.drop([selected]), "copy")
        self.assertEqual(desktop.dropped, {Path(selected.name)})
        desktop.source.set(str(self.source))
        self.assertIsNone(desktop.dropped)
        path = self.photo("test.png", 1)
        window = Review(root, [(path, path.name, signature(path), "Review", "strong_nudenet", None)])
        deadline = time.monotonic() + 5
        while not getattr(window, "image", None) and time.monotonic() < deadline:
            root.update()
            time.sleep(.01)
        self.assertIsNotNone(window.image)
        self.assertTrue(window.hidden)
        window.reveal.invoke()
        self.assertFalse(window.hidden)
        window.mark(True)
        self.assertIn(0, window.safe)
        window.mark(False)
        self.assertFalse(window.safe)
        from gallery import Gallery
        gallery = Gallery(window)
        deadline = time.monotonic() + 4
        button = gallery.grid.winfo_children()[0]
        while not hasattr(button, "photo") and time.monotonic() < deadline:
            root.update()
            time.sleep(.01)
        self.assertTrue(hasattr(button, "photo"))
        gallery.close()
        window.close()

    def test_drop_scope_and_html(self):
        for name in ("keep.png", "ignore.png", "folder/x.png", "other/y.png"):
            self.photo(name, 1)
        result = self.scan(options={"dropped": frozenset([Path("keep.png"), Path("folder")])})
        self.assertEqual(set(rows_from(result)), {"keep.png", str(Path("folder/x.png"))})
        self.assertEqual(result.duplicates + result.cached, 1)
        html = result.html.read_text(encoding="utf-8")
        rows = json.loads(html.split('id="data">')[1].split("</script>")[0])
        self.assertEqual(len(rows), 2)
        self.assertGreater(int(rows[0]["size_bytes"]), 0)
        self.assertGreater(int(rows[0]["modified_ms"]), 0)
        self.assertNotIn("ignore.png", html)

    def test_exclude_before_limit(self):
        for name in ("Cache/x.png", "work/Private/y.png", "work/Private2/z.png"):
            self.photo(name, 1)
        result = self.scan(options={"exclude": ("cache", "work/private"), "limit": 1})
        self.assertEqual(list(rows_from(result)), [str(Path("work/Private2/z.png"))])

    def test_safe_metadata_and_selective_copy(self):
        from scanner_engine import signature, safe_key
        from preferences import Preferences
        from review import Review
        path = self.photo("one.png", 1)
        snapshot = signature(path)
        prefs = Preferences(self.output / "prefs.json")
        prefs.safe.add(safe_key(path, snapshot))
        prefs.settings = {"threads": "2", "exclude": "Cache"}
        prefs.save()
        saved = Preferences(prefs.path)
        self.assertEqual(saved.settings, prefs.settings)
        self.assertIn(safe_key(path.resolve(), signature(path)), saved.safe)
        self.assertNotIn("one.png", prefs.path.read_text())
        self.assertNotIn(safe_key(path, (snapshot[0]+1, snapshot[1])), saved.safe)
        self.assertNotIn(safe_key(path, (snapshot[0], snapshot[1]+1)), saved.safe)
        self.assertNotIn(safe_key(self.source / "two.png", snapshot), saved.safe)
        result = self.scan(options={"safe_keys": frozenset(saved.safe)})
        self.assertEqual(rows_from(result)["one.png"]["marked_safe"], "1")
        self.assertFalse(result.copies)
        item = (path, Path("one.png"), snapshot, "NSFW")
        self.assertIn("Copied 1", Review.copy_files([item], self.output))

    def test_retry_only_failed_files(self):
        self.photo("good.png", 1)
        (self.source / "bad.png").write_bytes(b"bad")
        first = self.scan()
        self.assertEqual(first.failed, [Path("bad.png")])
        self.photo("bad.png", 3)
        second = self.scan(options={"retry": frozenset(first.failed)})
        self.assertEqual(list(rows_from(second)), ["bad.png"])
        self.assertFalse(second.failed)
        self.assertEqual(len(rows_from(first)), 2)
        with self.assertRaises(ValueError):
            self.scan(options={"threads": 7})

    def test_private_history(self):
        from preferences import Preferences
        path = self.output / "prefs.json"
        self.photo("secret.png", 1)
        result = self.scan()
        prefs = Preferences(path)
        prefs.dark = True
        prefs.record(result, "00:00:02")
        saved = Preferences(path)
        self.assertTrue(saved.dark)
        self.assertEqual(saved.history[0][3:5], [1, 1])
        self.assertNotIn("secret", path.read_text())

    def test_sampling_intervals(self):
        path = self.source / "constant.mp4"
        write_video(path, [(0, 0, 0)] * 49)
        for mode, count in (("quick", 3), ("balanced", 5), ("deep", 13)):
            with self.subTest(mode=mode):
                self.assertEqual(len(list(video_frames(path, Event(), mode))), count)

    def test_exact_repeated_samples_and_scene_threshold(self):
        from video_runtime import distinct_frames, scene_changed
        from config import CONFIG
        base = Image.new("RGB", (32, 18))
        threshold = CONFIG["sceneDifference"]
        self.assertTrue(scene_changed(base, Image.new("RGB", base.size, (threshold,)*3)))
        below = Image.new("RGB", base.size, (threshold,)*3)
        below.putpixel((0, 0), (threshold-1, threshold, threshold))
        self.assertFalse(scene_changed(base, below))
        corner = base.copy()
        corner.putpixel((0, 0), (1, 0, 0))
        other = Image.new("RGB", (18, 32))
        frames = [base, base.copy(), corner, corner.copy(), base, other]
        self.assertEqual(list(distinct_frames(iter_image for iter_image in frames)), [base, corner, base, other])

    def test_static_video_predicts_once(self):
        write_video(self.source / "still.mp4", [(0, 0, 0)] * 49)
        with patch.object(self.model, "predict", return_value=Scores(0.1, 0.1)) as predict:
            result = self.scan(options={"media": "videos", "video_mode": "deep"})
            self.assertEqual(result.counts["Normal"], 1)
            self.assertEqual(predict.call_count, 1)

    def test_short_scene_and_modes(self):
        path = self.source / "short.mp4"
        write_video(path, [(0, 0, 0)] * 4 + [(255, 255, 255)] * 4 + [(0, 0, 0)] * 20)
        def samples(mode):
            return [frame.getpixel((0, 0))[0] for frame in video_frames(path, Event(), mode)]
        self.assertLess(max(samples("quick")), 20)
        self.assertGreater(max(samples("balanced")), 230)
        self.assertGreater(len(samples("deep")), len(samples("balanced")))

    def test_gif_later_frame_overrides_review_and_invalidates_cache(self):
        images = [Image.new("RGB", (32, 32), (i, 0, 0)) for i in (3, 2, 1)]
        images[0].save(self.source / "test.gif", save_all=True, append_images=images[1:])
        result = self.scan()
        self.assertEqual((self.model.calls, result.counts["NSFW"]), (3, 1))
        self.assertEqual(self.scan().cached, 1)
        result = self.scan(options={"nude": 0.8})
        self.assertEqual((result.cached, result.counts["Review"]), (0, 1))


if __name__ == "__main__":
    unittest.main()
