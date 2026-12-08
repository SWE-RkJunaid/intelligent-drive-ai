"""Drawn road and driver scenes. They exercise the pipeline; they are not realistic.

A detector trained on photographs should not be expected to recognise them.
"""

import itertools

import cv2
import numpy as np

from app.hal.interfaces import SensorAdapter
from app.hal.simulated.world import ScenarioPlayer, Snapshot
from app.hal.types import CameraFrame

FRAME_IDS = itertools.count(1)
FOCAL_PX = 600.0  # for a 640 px wide frame
CAR_SIZE_M = (1.8, 1.5)  # width, height


class SimulatedCamera(SensorAdapter):
    mode = "simulated"
    driver = "simulated.camera"

    def __init__(
        self, name: str, player: ScenarioPlayer, width: int = 640, height: int = 360
    ) -> None:
        super().__init__(name)
        if not (160 <= width <= 1920 and 120 <= height <= 1080):
            raise ValueError("camera size must be between 160x120 and 1920x1080")
        self._player = player
        self._size = (width, height)

    def sample(self) -> CameraFrame:
        snapshot = self._player.snapshot()
        draw = _draw_driver if self.name == "driver_camera" else _draw_road
        image = draw(self._size, snapshot)
        cv2.putText(image, "SIMULATED", (10, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 220, 255), 2)
        return CameraFrame(image, next(FRAME_IDS))


def _draw_road(size: tuple[int, int], snapshot: Snapshot) -> np.ndarray:
    width, height = size
    horizon, centre = int(height * 0.45), width // 2
    image = np.full((height, width, 3), (170, 140, 110), np.uint8)
    image[horizon:] = (70, 70, 70)
    for offset in (-width // 2, width // 2):
        cv2.line(image, (centre, horizon), (centre + offset, height - 1), (220, 220, 220), 3)

    focal = FOCAL_PX * width / 640
    distance = max(snapshot.state.lead_distance_m, 2.0)
    car_w, car_h = (int(focal * metres / distance) for metres in CAR_SIZE_M)
    bottom = min(height - 1, horizon + int(focal * 1.3 / distance))  # camera 1.3 m high
    top_left = (centre - car_w // 2, bottom - car_h)
    cv2.rectangle(image, top_left, (centre + car_w // 2, bottom), (40, 40, 160), -1)
    return image


def _draw_driver(size: tuple[int, int], snapshot: Snapshot) -> np.ndarray:
    width, height = size
    state = snapshot.state
    image = np.full((height, width, 3), (45, 40, 35), np.uint8)
    unit = height // 10
    cx, cy = width // 2, height // 2 + int(state.head_pitch_deg / 25.0 * unit)
    cv2.ellipse(image, (cx, cy), (unit * 3, unit * 4), 0, 0, 360, (140, 170, 210), -1)
    eye_height = max(1, int(unit * 0.35 * state.eyes_open))
    for side in (-1, 1):
        eye = (cx + side * unit, cy - unit)
        cv2.ellipse(image, eye, (unit // 2, eye_height), 0, 0, 360, (40, 30, 30), -1)
    mouth_height = max(2, int(unit * (0.1 + 0.9 * state.yawn)))
    cv2.ellipse(image, (cx, cy + unit * 2), (unit, mouth_height), 0, 0, 360, (60, 50, 120), -1)
    return image
