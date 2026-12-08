"""Data exchanged between the hardware layer and the rest of the application."""

from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

Mode = Literal["real", "simulated", "replay"]
HealthState = Literal["ok", "degraded", "offline"]
AlertLevel = Literal["info", "caution", "warning", "critical"]


@dataclass(frozen=True)
class SensorInfo:
    id: str
    kind: str
    mode: Mode
    driver: str


@dataclass(frozen=True)
class Sample:
    t_monotonic: float
    t_utc_ms: int
    mode: Mode
    valid: bool
    payload: Any


@dataclass(frozen=True)
class CameraFrame:
    image: np.ndarray  # BGR
    frame_id: int

    @property
    def width(self) -> int:
        return self.image.shape[1]

    @property
    def height(self) -> int:
        return self.image.shape[0]


@dataclass(frozen=True)
class RadarTarget:
    range_m: float
    azimuth_deg: float
    rel_speed_mps: float  # negative means closing


@dataclass(frozen=True)
class RadarScan:
    targets: tuple[RadarTarget, ...]


@dataclass(frozen=True)
class GpsFix:
    lat: float
    lon: float
    speed_kmh: float
    heading_deg: float
    accuracy_m: float
    has_fix: bool = True


@dataclass(frozen=True)
class ImuReading:
    """Specific force in g (a level, stationary sensor reads z = 1) and rotation in deg/s.

    Axes: x forward, y left, z up.
    """

    accel_g: tuple[float, float, float]
    gyro_dps: tuple[float, float, float]


@dataclass(frozen=True)
class ObdReading:
    speed_kmh: float
    rpm: float
    throttle_pct: float


@dataclass(frozen=True)
class AudioLevel:
    """Loudness only, from 0 to 1. No audio is kept."""

    rms: float
    peak: float


@dataclass(frozen=True)
class Alert:
    level: AlertLevel
    type: str
    message: str
    is_simulated: bool
