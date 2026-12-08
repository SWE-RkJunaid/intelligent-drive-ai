"""A recorded video used as a camera. It loops and is always marked as replay.

Playback follows the video's own clock: frames are skipped when the camera is polled
more slowly than the video was recorded, so speeds seen in the picture stay true.
"""

from collections.abc import Callable
from pathlib import Path

import cv2

from app.core.clock import monotonic
from app.core.config import REPO_ROOT
from app.hal.hardware.webcam import downscale
from app.hal.interfaces import SensorAdapter
from app.hal.simulated.camera import FRAME_IDS
from app.hal.types import CameraFrame


class VideoFileCamera(SensorAdapter):
    mode = "replay"
    driver = "opencv.video_file"

    def __init__(
        self, name: str, path: str, width: int = 640, clock: Callable[[], float] = monotonic
    ) -> None:
        super().__init__(name)
        self._path: Path = REPO_ROOT / path
        self._width = width
        self._clock = clock
        self._capture = None
        self._fps = 30.0
        self._started: float | None = None
        self._next = 0  # index of the next frame to be read

    def start(self) -> None:
        self._capture = cv2.VideoCapture(str(self._path))
        if not self._capture.isOpened():
            raise RuntimeError(f"Cannot open video file {self._path}")
        fps = self._capture.get(cv2.CAP_PROP_FPS)
        self._fps = fps if 0 < fps <= 240 else 30.0
        self._started, self._next = None, 0

    def sample(self) -> CameraFrame | None:
        now = self._clock()
        if self._started is None:
            self._started = now
        due = int((now - self._started) * self._fps + 1e-6)
        if due < self._next:
            return None  # polled faster than the video's frame rate
        ok = True
        while ok and self._next < due:
            ok = self._capture.grab()
            self._next += 1
        ok, image = self._capture.read() if ok else (False, None)
        self._next += 1
        if not ok:  # end of file: rewind once
            self._capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
            self._started, self._next = now, 1
            ok, image = self._capture.read()
        if not ok:
            raise RuntimeError(f"Cannot read video file {self._path}")
        return CameraFrame(downscale(image, self._width), next(FRAME_IDS))

    def stop(self) -> None:
        if self._capture is not None:
            self._capture.release()
            self._capture = None
