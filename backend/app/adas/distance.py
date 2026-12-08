"""Distance from a single camera, using the pinhole model and typical object heights.

These are estimates. Error grows with range and with how far an object's real height
differs from the typical one, and is unknown until checked against measured distances.
"""

import math
from dataclasses import dataclass

from app.core.config import CameraSettings

EDGE_PX = 2.0
DISAGREEMENT = 0.4


@dataclass(frozen=True)
class DistanceEstimate:
    distance_m: float
    lateral_m: float  # positive to the right of the camera axis
    azimuth_deg: float
    low_confidence: bool


def focal_length_px(frame_width: int, horizontal_fov_deg: float) -> float:
    return (frame_width / 2) / math.tan(math.radians(horizontal_fov_deg) / 2)


def estimate_distance(
    box: tuple[float, float, float, float],
    object_height_m: float,
    frame_size: tuple[int, int],
    camera: CameraSettings,
) -> DistanceEstimate:
    width, height = frame_size
    x1, y1, x2, y2 = box
    focal = focal_length_px(width, camera.horizontal_fov_deg)
    distance = focal * object_height_m / max(y2 - y1, 1.0)
    offset = (x1 + x2) / 2 - width / 2

    # A box cut by the top or bottom of the searched area is shorter than the object,
    # so Z reads too far.
    top, bottom = camera.roi[1] * height, camera.roi[3] * height
    truncated = y1 <= top + EDGE_PX or y2 >= bottom - EDGE_PX
    # Cross-check with where the object meets a flat road.
    below_horizon = y2 - camera.horizon_ratio * height
    disagrees = False
    if below_horizon > 1.0:
        ground = focal * camera.height_m / below_horizon
        disagrees = abs(ground - distance) / distance > DISAGREEMENT
    return DistanceEstimate(
        distance_m=distance,
        lateral_m=offset * distance / focal,
        azimuth_deg=math.degrees(math.atan2(offset, focal)),
        low_confidence=truncated or disagrees,
    )
