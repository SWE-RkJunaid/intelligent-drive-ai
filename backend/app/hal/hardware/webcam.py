"""A real camera through OpenCV (built-in, USB or V4L2)."""

import cv2

from app.hal.interfaces import SensorAdapter
from app.hal.simulated.camera import FRAME_IDS
from app.hal.types import CameraFrame


def downscale(image, max_width: int):
    height, width = image.shape[:2]
    if width <= max_width:
        return image
    size = (max_width, round(height * max_width / width))
    return cv2.resize(image, size, interpolation=cv2.INTER_AREA)


class WebcamCamera(SensorAdapter):
    mode = "real"
    driver = "opencv.webcam"

    def __init__(self, name: str, index: int = 0, width: int = 640) -> None:
        super().__init__(name)
        self._index = index
        self._width = width
        self._capture = None

    def start(self) -> None:
        self._capture = cv2.VideoCapture(self._index)
        if not self._capture.isOpened():
            raise RuntimeError(
                f"Cannot open camera {self._index}. Check it is connected and that this "
                "terminal has camera permission (make camera-check)."
            )
        self._capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    def sample(self) -> CameraFrame:
        ok, image = self._capture.read()
        if not ok:
            raise RuntimeError(f"Camera {self._index} stopped delivering frames")
        return CameraFrame(downscale(image, self._width), next(FRAME_IDS))

    def stop(self) -> None:
        if self._capture is not None:
            self._capture.release()
            self._capture = None
