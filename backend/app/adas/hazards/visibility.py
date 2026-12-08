"""Experimental image heuristics for night, fog and red tail-lights.

Simple brightness and contrast rules, not a trained classifier. Rain is not detected.
A visual pothole model can be plugged in through RoadDefectDetector.
"""

from collections import deque
from dataclasses import dataclass
from typing import Literal, Protocol

import cv2
import numpy as np

Condition = Literal["clear", "night", "fog"]
NIGHT_BRIGHTNESS = 60.0
FOG_DARK_CHANNEL = 150.0
FOG_CONTRAST = 32.0


@dataclass(frozen=True)
class Visibility:
    condition: Condition
    brightness: float
    contrast: float
    dark_channel: float
    tail_lights: int  # counted only at night


class RoadDefectDetector(Protocol):
    """For a future secondary model. None is installed."""

    def detect(self, image: np.ndarray) -> list[tuple[str, float]]: ...


def analyze_visibility(image: np.ndarray) -> Visibility:
    small = cv2.resize(image, (160, 90), interpolation=cv2.INTER_AREA)
    grey = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    brightness, contrast = float(grey.mean()), float(grey.std())
    # Haze lifts even the darkest colour channel of each neighbourhood.
    dark = float(cv2.erode(small.min(axis=2), np.ones((5, 5), np.uint8)).mean())
    if brightness < NIGHT_BRIGHTNESS:
        condition: Condition = "night"
    elif dark > FOG_DARK_CHANNEL and contrast < FOG_CONTRAST:
        condition = "fog"
    else:
        condition = "clear"
    lights = count_tail_lights(image) if condition == "night" else 0
    return Visibility(condition, round(brightness, 1), round(contrast, 1), round(dark, 1), lights)


def count_tail_lights(image: np.ndarray) -> int:
    height = image.shape[0]
    hsv = cv2.cvtColor(image[height // 3 :], cv2.COLOR_BGR2HSV)
    red = cv2.inRange(hsv, (0, 150, 150), (10, 255, 255))
    red |= cv2.inRange(hsv, (170, 150, 150), (180, 255, 255))
    count, _labels, stats, _centres = cv2.connectedComponentsWithStats(red)
    areas = stats[1:count, cv2.CC_STAT_AREA]
    return int(((areas >= 6) & (areas <= 1500)).sum())  # a plain int, for JSON


class VisibilityFilter:
    """Report a condition only when most recent frames agree."""

    def __init__(self, window: int = 5) -> None:
        self._recent: deque[Condition] = deque(maxlen=window)
        self.condition: Condition = "clear"

    def update(self, observed: Condition) -> bool:
        self._recent.append(observed)
        agreed = max(set(self._recent), key=self._recent.count)
        needed = self._recent.maxlen // 2 + 1
        if agreed != self.condition and self._recent.count(agreed) >= needed:
            self.condition = agreed
            return True
        return False
