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

MODEL_DIR = Path(__file__).resolve().parent / "models"
FALCONS_REVISION = "1ceb3c7fe1e9f3f2507e6df577437f23a9149fd5"
NUDENET_REVISION = "6ccc81c6c305cccfd46d92b414f8a5c0a816574d"
MODEL_KEY = f"2/{FALCONS_REVISION}/{NUDENET_REVISION}"
CPU = "CPUExecutionProvider"
GPU = "DmlExecutionProvider"

MODELS = {
    "falconsai.onnx": (
        f"https://huggingface.co/onnx-community/nsfw_image_detection-ONNX/resolve/{FALCONS_REVISION}/onnx/model.onnx",
        "a4316a4fb750169ac4fcabaabee1fcbd982b0ee8c0cc63fe3e944954bb9a7d9c",
        343401688,
    ),
    "nudenet-320n.onnx": (
        f"https://raw.githubusercontent.com/notAI-tech/NudeNet/{NUDENET_REVISION}/nudenet/320n.onnx",
        "c15d8273adad2d0a92f014cc69ab2d6c311a06777a55545f2c4eb46f51911f0f",
        12150158,
    ),
}

# Class indices in the upstream 320n model. Faces, feet and covered skin
# are excluded. The detector's highest explicit class score is used.
EXPLICIT_CLASSES = {
    2: "BUTTOCKS_EXPOSED",
    3: "FEMALE_BREAST_EXPOSED",
    4: "FEMALE_GENITALIA_EXPOSED",
    6: "ANUS_EXPOSED",
    14: "MALE_GENITALIA_EXPOSED",
}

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
    def __init__(self, device="auto"):
        self.models = {}
        for name, (_, _, size) in MODELS.items():
            path = MODEL_DIR / name
            if not path.is_file() or path.stat().st_size != size:
                raise ValueError(f"Missing model {name}. Run Setup.cmd.")
            self.models[name] = self._load(path, device)

    @staticmethod
    def _load(path, device):
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(6, os.cpu_count() or 1)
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
        return float(weights[1] / weights.sum())

    def nude_score(self, image):
        nudenet = self.models["nudenet-320n.onnx"]
        detector_input, width, height = nudenet_input(image)
        detector_output = nudenet.run(None, {nudenet.get_inputs()[0].name: detector_input})[0]
        return nudenet_score(detector_output, width, height)

    def predict(self, image):
        center, middle = detail_views(image)
        falcons = self.falcons_score(image)
        falcons_center = falcons_middle = 0.0
        # An unconfirmed image classifier result needs support from two crops.
        if falcons >= 0.05:
            falcons_center = self.falcons_score(center)
            if falcons_center >= 0.05:
                falcons_middle = self.falcons_score(middle)
        nude, label = max((self.nude_score(view) for view in (image, center, middle)), key=lambda score: score[0])
        if not all(0 <= score <= 1 for score in (falcons, falcons_center, falcons_middle, nude)):
            raise ValueError("The model returned an invalid result.")
        return Scores(falcons, nude, label, falcons_center, falcons_middle)
