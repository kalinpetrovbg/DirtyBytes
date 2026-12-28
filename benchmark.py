"""Reproducible CPU benchmark with the shipped ONNX models and generated media."""
import argparse
import hashlib
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path
from threading import Event
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / ".packages"), str(ROOT)]

from PIL import Image, ImageDraw

from config import RULES, THRESHOLDS
from duplicates import DuplicateIndex
from models_runtime import Classifier, MODELS, MODEL_DIR, Scores, detail_views, read_image
from video_runtime import video_frames


def corpus(folder):
    import av
    originals = []
    images = []
    for i in range(8):
        image = Image.new("RGB", (640, 360), (25 + i * 18, 60, 110))
        draw = ImageDraw.Draw(image)
        for j in range(18):
            x = (i * 43 + j * 31) % 530
            draw.ellipse((x, j * 14, x + 100, j * 14 + 90), fill=(200, 30 + 9 * j, 20 * i))
        path = folder / f"image-{i}.png"
        image.save(path)
        originals.append(path)
        images.append(image)
    path = folder / "video.mp4"
    with av.open(str(path), "w") as out:
        stream = out.add_stream("mpeg4", rate=8, width=640, height=360, pix_fmt="yuv420p")
        for i in range(48):
            for packet in stream.encode(av.VideoFrame.from_image(images[i // 8])):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    originals.append(path)
    return originals + [shutil.copyfile(p, folder / ("copy-" + p.name)) for p in originals]


def signature(path):
    info = path.stat()
    return info.st_size, info.st_mtime_ns


def measure(paths, model, mode):
    start = time.perf_counter()
    stop = Event()
    index = DuplicateIndex(signature, stop)
    decisions = []
    evaluated = 0
    options = SimpleNamespace(**THRESHOLDS)
    for path in paths:
        snap = signature(path)
        if mode == "deduplicated":
            digest, previous = index.lookup(path, snap, path.suffix)
            if previous is not None:
                decisions.append(previous)
                continue
        frames = video_frames(path, stop) if path.suffix == ".mp4" else [read_image(path)]
        categories = []
        for image in frames:
            evaluated += 1
            if mode == "six_views":
                views = (image, *detail_views(image))
                f, center, middle = map(model.falcons_score, views)
                n, label = max(map(model.nude_score, views), key=lambda hit: hit[0])
                scores = Scores(f, n, label, center, middle)
            else:
                scores = model.predict(image, options)
            rule = next(r for r in RULES if all(
                getattr(scores, field) >= THRESHOLDS[key]
                for field, keys in r["minimum"].items() for key in keys))
            categories.append(rule["reason"])
            if rule["category"] == "NSFW":
                break
        decisions.append(categories)
        if mode == "deduplicated":
            index.remember(path, snap, path.suffix, digest, categories)
    return time.perf_counter() - start, evaluated, decisions


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=3)
    rounds = parser.parse_args().rounds
    if rounds < 1:
        parser.error("Use a positive number of rounds")
    for filename, (_, expected, _) in MODELS.items():
        with (MODEL_DIR / filename).open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
                raise ValueError(f"Unverified model: {filename}")
    model = Classifier("cpu")
    with tempfile.TemporaryDirectory() as temp:
        paths = corpus(Path(temp))
        measure(paths[:1], model, "six_views")
        modes = ["six_views", "optimized", "deduplicated"]
        samples = {mode: [] for mode in modes}
        counts = {}
        reference = None
        for i in range(rounds):
            for mode in modes:
                elapsed, counts[mode], decisions = measure(paths, model, mode)
                if reference is not None and reference != decisions:
                    raise RuntimeError(f"Classification mismatch: {mode}")
                reference = decisions
                samples[mode].append(elapsed)
                print(f"Round {i + 1} {mode}: {elapsed:.3f}s", flush=True)
            modes = modes[1:] + modes[:1]
        print(f"{model.backend}, {len(paths)} files, {rounds} rounds, identical decisions")
        for mode, times in samples.items():
            median = statistics.median(times)
            print(f"{mode}: {counts[mode]} frames, {median:.3f}s median, {len(paths)/median:.2f} files/s")


if __name__ == "__main__":
    main()
