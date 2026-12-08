"""The custom YOLOv11 model, through ONNX Runtime or Ultralytics.

There is no fallback model: if the files cannot be verified, loading fails.

Frames are resized the way the training images were prepared. This dataset was
stretched to a square, so "stretch" is the default.
"""

import ast
import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, Protocol

import cv2
import numpy as np
import yaml

from app.vision.types import Detection

Resize = Literal["stretch", "letterbox"]
PAD_VALUE = 114


class ModelError(RuntimeError):
    pass


class Detector(Protocol):
    backend: str
    provider: str
    names: tuple[str, ...]

    def detect(self, image: np.ndarray, min_conf: float) -> list[Detection]: ...


def load_class_names(data_yaml: Path) -> tuple[str, ...]:
    if not data_yaml.is_file():
        raise ModelError(f"Missing class file {data_yaml.name}")
    names = (yaml.safe_load(data_yaml.read_text(encoding="utf-8")) or {}).get("names")
    if isinstance(names, dict):
        names = [names[key] for key in sorted(names)]
    if not names:
        raise ModelError(f"{data_yaml.name} lists no class names")
    return tuple(str(name) for name in names)


def verify_checksum(model: Path) -> None:
    """Compare with manifest.json written at export, so a swapped file is noticed."""
    if not model.is_file():
        raise ModelError(f"Missing model file {model.name}")
    manifest = model.parent / "manifest.json"
    if not manifest.is_file():
        raise ModelError("Missing manifest.json; run: make export-model")
    expected = json.loads(manifest.read_text(encoding="utf-8"))["sha256"].get(model.name)
    if expected != hashlib.sha256(model.read_bytes()).hexdigest():
        raise ModelError(f"{model.name} does not match manifest.json; run: make export-model")


def _check_names(found: dict[int, str], expected: tuple[str, ...]) -> None:
    if tuple(found[key] for key in sorted(found)) != expected:
        raise ModelError(f"Model classes {found} do not match data.yaml {list(expected)}")


def prepare(image: np.ndarray, size: int, resize: Resize):
    """Return the square input and the (scale_x, scale_y, pad_x, pad_y) used."""
    height, width = image.shape[:2]
    if resize == "stretch":
        square = cv2.resize(image, (size, size), interpolation=cv2.INTER_LINEAR)
        return square, (size / width, size / height, 0, 0)
    scale = min(size / width, size / height)
    new_width, new_height = round(width * scale), round(height * scale)
    pad_x, pad_y = (size - new_width) // 2, (size - new_height) // 2
    square = np.full((size, size, 3), PAD_VALUE, np.uint8)
    square[pad_y : pad_y + new_height, pad_x : pad_x + new_width] = cv2.resize(
        image, (new_width, new_height), interpolation=cv2.INTER_LINEAR
    )
    return square, (new_width / width, new_height / height, pad_x, pad_y)


def to_detections(
    rows: Sequence[Sequence[float]],
    transform: tuple[float, float, float, float],
    frame_shape: tuple[int, ...],
    names: tuple[str, ...],
    min_conf: float,
) -> list[Detection]:
    """Rows are x1, y1, x2, y2, confidence, class in model-input pixels."""
    scale_x, scale_y, pad_x, pad_y = transform
    height, width = frame_shape[:2]
    detections = []
    for x1, y1, x2, y2, conf, class_id in rows:
        index = int(class_id)
        if conf < min_conf or not 0 <= index < len(names):
            continue
        box = (
            float(np.clip((x1 - pad_x) / scale_x, 0, width)),
            float(np.clip((y1 - pad_y) / scale_y, 0, height)),
            float(np.clip((x2 - pad_x) / scale_x, 0, width)),
            float(np.clip((y2 - pad_y) / scale_y, 0, height)),
        )
        if box[2] > box[0] and box[3] > box[1]:
            detections.append(Detection(index, names[index], float(conf), box))
    return detections


class OnnxDetector:
    """best.onnx with non-maximum suppression inside the graph."""

    backend = "onnx"

    def __init__(
        self,
        model: Path,
        data_yaml: Path,
        *,
        imgsz: int = 512,
        resize: Resize = "stretch",
        provider: str = "cpu",
        threads: int = 4,
    ) -> None:
        import onnxruntime as ort

        self.names = load_class_names(data_yaml)
        verify_checksum(model)
        # CoreML is not offered: with NMS in the graph it fails on frames with no detections.
        wanted = {"cpu": "CPUExecutionProvider", "cuda": "CUDAExecutionProvider"}
        if wanted[provider] not in ort.get_available_providers():
            raise ModelError(f"ONNX Runtime has no '{provider}' provider on this machine")
        providers = list(dict.fromkeys([wanted[provider], "CPUExecutionProvider"]))
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        # Idle threads sleep instead of spinning, leaving the CPU to other modules.
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._session = ort.InferenceSession(str(model), options, providers=providers)
        self.provider = self._session.get_providers()[0].removesuffix("ExecutionProvider")
        metadata = self._session.get_modelmeta().custom_metadata_map
        _check_names(ast.literal_eval(metadata["names"]), self.names)
        shape = self._session.get_inputs()[0].shape
        if shape != [1, 3, imgsz, imgsz]:
            raise ModelError(f"Model input is {shape}, but imgsz is {imgsz}")
        if self._session.get_outputs()[0].shape[-1] != 6:
            raise ModelError("Expected an export with nms=True")
        self._input = self._session.get_inputs()[0].name
        self._size = imgsz
        self._resize = resize

    def detect(self, image: np.ndarray, min_conf: float) -> list[Detection]:
        square, transform = prepare(image, self._size, self._resize)
        tensor = square[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        rows = self._session.run(None, {self._input: np.ascontiguousarray(tensor)})[0][0]
        return to_detections(rows, transform, image.shape, self.names, min_conf)


class UltralyticsDetector:
    """best.pt, or a TensorRT engine built from it. Needs the model environment."""

    def __init__(
        self,
        model: Path,
        data_yaml: Path,
        *,
        imgsz: int = 512,
        resize: Resize = "stretch",
        backend: str = "pt",
    ) -> None:
        self.names = load_class_names(data_yaml)
        verify_checksum(model)  # before loading: a .pt file can execute code
        try:
            from ultralytics import YOLO
        except ImportError as error:
            raise ModelError("Ultralytics is not installed; use: make run-pt") from error
        self._model = YOLO(str(model), task="detect")
        _check_names(self._model.names, self.names)
        self.backend = backend
        self.provider = "Ultralytics"
        self._size = imgsz
        self._resize = resize

    def detect(self, image: np.ndarray, min_conf: float) -> list[Detection]:
        square, transform = prepare(image, self._size, self._resize)
        result = self._model.predict(
            square, imgsz=self._size, conf=min_conf, iou=0.45, max_det=100, verbose=False
        )[0]
        rows = result.boxes.data.cpu().numpy()
        return to_detections(rows, transform, image.shape, self.names, min_conf)
