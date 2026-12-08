from app.core.config import VisionSettings
from app.vision.detectors import Detector, OnnxDetector, UltralyticsDetector


def build_detector(config: VisionSettings) -> Detector:
    if config.backend == "onnx":
        return OnnxDetector(
            config.onnx,
            config.data,
            imgsz=config.imgsz,
            resize=config.resize,
            provider=config.provider,
            threads=config.threads,
        )
    weights = config.pt if config.backend == "pt" else config.engine
    return UltralyticsDetector(
        weights, config.data, imgsz=config.imgsz, resize=config.resize, backend=config.backend
    )
