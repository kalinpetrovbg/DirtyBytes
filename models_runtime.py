import hashlib
import os
import shutil
import warnings
from dataclasses import dataclass
from pathlib import Path
from urllib.request import urlopen

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from config import CONFIG

MODEL_DIR = Path(__file__).resolve().parent / "models"
MODEL_KEY = "3/" + hashlib.sha256(repr((CONFIG["models"], CONFIG["labels"])).encode()).hexdigest()
CPU = "CPUExecutionProvider"
GPU = "DmlExecutionProvider"
MODELS = {m["file"]: (m["url"], m["hash"], m["size"]) for m in CONFIG["models"]}
EXPLICIT_CLASSES = {int(key): name for key, name in CONFIG["labels"].items()}

register_heif_opener(thumbnails=False, depth_images=False)


@dataclass(frozen=True)
class Scores:
    falconsai: float
    nudenet: float
    nudenet_label: str = ""
    falconsai_center: float = 0
    falconsai_middle: float = 0


def install_models():
    MODEL_DIR.mkdir(exist_ok=True)
    for name, (url, expected_hash, size) in MODELS.items():
        path = MODEL_DIR / name
        if path.is_file() and path.stat().st_size == size:
            with path.open("rb") as existing:
                if hashlib.file_digest(existing, "sha256").hexdigest() == expected_hash:
                    print(f"Verified {name}", flush=True)
                    continue
        temporary = path.with_suffix(".download")
        try:
            print(f"Downloading {name} ({size / 1_000_000:.0f} MB)...", flush=True)
            with urlopen(url, timeout=60) as response, temporary.open("wb") as target:
                shutil.copyfileobj(response, target, length=1024 * 1024)
            with temporary.open("rb") as downloaded:
                actual_hash = hashlib.file_digest(downloaded, "sha256").hexdigest()
            if actual_hash != expected_hash:
                raise ValueError(f"Unexpected checksum for {name}")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def gif_frames(path, stop):
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(path) as image:
            index = 0
            while not stop.is_set():
                try:
                    image.seek(index)
                except EOFError:
                    return
                frame = image.convert("RGB")
                frame.thumbnail((768, 768), Image.Resampling.BILINEAR)
                yield frame
                index += 1


def read_image(path: Path) -> Image.Image:
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(path) as original:
            if original.format == "JPEG":
                original.draft("RGB", (640, 640))
            image = ImageOps.exif_transpose(original)
            image.thumbnail((768, 768), Image.Resampling.BILINEAR)
            return image.convert("RGB")


def falcons_input(image):
    pixels = np.asarray(image.resize((224, 224), Image.Resampling.BILINEAR), dtype=np.float32)
    return np.ascontiguousarray((pixels / 127.5 - 1).transpose(2, 0, 1)[None, ...])


def nudenet_input(image):
    scale = 320 / max(image.size)
    width, height = (max(1, round(side * scale)) for side in image.size)
    pixels = np.asarray(image.resize((width, height), Image.Resampling.BILINEAR), dtype=np.float32)
    padded = np.zeros((1, 3, 320, 320), dtype=np.float32)
    # Match the BGR order in NudeNet's file-based preprocessing.
    padded[0, :, :height, :width] = pixels[:, :, ::-1].transpose(2, 0, 1) / 255
    return padded, width, height


def nudenet_score(output, width, height):
    if output.ndim != 3 or output.shape[1] != 22:
        raise ValueError(f"Unexpected NudeNet output shape {output.shape}")
    predictions = output[0].T
    probabilities = predictions[:, 4:]
    winners = probabilities.argmax(axis=1)
    in_image = (
        (predictions[:, 0] >= 0)
        & (predictions[:, 0] < width)
        & (predictions[:, 1] >= 0)
        & (predictions[:, 1] < height)
    )
    indices = np.flatnonzero(in_image & np.isin(winners, list(EXPLICIT_CLASSES)))
    if not len(indices):
        return 0.0, ""
    best = indices[probabilities[indices, winners[indices]].argmax()]
    score = float(probabilities[best, winners[best]])
    if score < 0.25:
        return 0.0, ""
    return score, EXPLICIT_CLASSES[winners[best]]


def detail_views(image):
    width, height = image.size
    x, y, top = round(width / 8), round(height / 8), round(height * 0.15)
    center = image.crop((x, y, width - x, height - y))
    middle = image.crop((0, top, width, height - top))
    return center, middle


class Classifier:
    def __init__(self, device="auto", threads=0):
        self.models = {}
        for name, (_, _, size) in MODELS.items():
            path = MODEL_DIR / name
            if not path.is_file() or path.stat().st_size != size:
                raise ValueError(f"Missing model {name}. Run Setup.cmd.")
            self.models[name] = self._load(path, device, threads)

    @staticmethod
    def _load(path, device, threads=0):
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(threads or 6, os.cpu_count() or 1)
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        side = 320 if path.name == "nudenet-320n.onnx" else 224
        for name, value in {"batch_size": 1, "batch": 1, "num_channels": 3, "height": side, "width": side}.items():
            options.add_free_dimension_override_by_name(name, value)
        if device != "cpu" and GPU in ort.get_available_providers():
            options.enable_mem_pattern = False
            model = ort.InferenceSession(path, sess_options=options, providers=[GPU, CPU])
            if GPU in model.get_providers():
                if device == "gpu":
                    model.disable_fallback()
                return model
        if device == "gpu":
            raise ValueError(f"DirectML is unavailable for {path.name}. Choose Automatic or CPU.")
        return ort.InferenceSession(path, sess_options=options, providers=[CPU])

    @property
    def backend(self):
        labels = ("Falconsai", "NudeNet")
        modes = ("GPU" if GPU in model.get_providers() else "CPU" for model in self.models.values())
        return " / ".join(f"{label} {mode}" for label, mode in zip(labels, modes))

    def falcons_score(self, image):
        falcons = self.models["falconsai.onnx"]
        logits = falcons.run(None, {falcons.get_inputs()[0].name: falcons_input(image)})[0][0]
        weights = np.exp(logits - np.max(logits))
        score = float(weights[1] / weights.sum())
        if not 0 <= score <= 1:
            raise ValueError("Invalid Falconsai result.")
        return score

    def nude_score(self, image):
        nudenet = self.models["nudenet-320n.onnx"]
        detector_input, width, height = nudenet_input(image)
        detector_output = nudenet.run(None, {nudenet.get_inputs()[0].name: detector_input})[0]
        score, label = nudenet_score(detector_output, width, height)
        if not 0 <= score <= 1:
            raise ValueError("Invalid NudeNet result.")
        return score, label

    def predict(self, image, options):
        # A joint hit is final. A single-model hit still needs all detector views.
        falcons = self.falcons_score(image)
        nude, label = self.nude_score(image)
        center_score = middle_score = -1.0  # Unmeasured, exported as an empty cell.
        if not (falcons >= options.review and nude >= options.nude):
            center, middle = detail_views(image)
            for view in (center, middle):
                candidate, name = self.nude_score(view)
                if candidate > nude:
                    nude, label = candidate, name
                if falcons >= options.review and nude >= options.nude:
                    break
            if falcons >= options.review and nude < options.nude:
                center_score = self.falcons_score(center)
                if center_score >= options.high:
                    middle_score = self.falcons_score(middle)
        return Scores(falcons, nude, label, center_score, middle_score)
