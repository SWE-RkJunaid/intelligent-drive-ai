"""Road impacts (potholes, speed breakers) from vertical acceleration.

One accelerometer cannot reliably tell a pothole from a speed breaker, so both are
reported as "road_impact". Violent events belong to crash detection and are ignored.
"""

from dataclasses import dataclass

from app.hal.types import ImuReading

MIN_SPEED_KMH = 10.0
CRASH_G = 4.0
REFRACTORY_S = 1.0


@dataclass(frozen=True)
class Impact:
    peak_g: float
    confidence: float


class ImpactDetector:
    def __init__(self, threshold_g: float) -> None:
        self._threshold = threshold_g
        self._quiet_until = 0.0

    def update(self, reading: ImuReading, speed_kmh: float | None, now: float) -> Impact | None:
        x, y, z = reading.accel_g
        vertical = abs(z - 1.0)
        total = (x * x + y * y + (z - 1.0) ** 2) ** 0.5
        if total >= CRASH_G:
            self._quiet_until = now + 5.0
            return None
        if (
            now < self._quiet_until
            or vertical < self._threshold
            or speed_kmh is None
            or speed_kmh < MIN_SPEED_KMH
        ):
            return None
        self._quiet_until = now + REFRACTORY_S
        confidence = min(0.9, 0.4 + 0.25 * (vertical - self._threshold))
        return Impact(round(vertical, 2), round(confidence, 2))
