"""Combine speed, position and motion readings into one picture of the vehicle.

Distance fusion between camera and radar arrives with the ADAS modules (Phase 4).
"""

import math
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from app.core.clock import monotonic
from app.core.event_bus import EventBus
from app.hal.manager import sample_topic
from app.hal.types import Sample

# A reading older than this is not used.
MAX_AGE_S = {"obd": 1.0, "gps": 2.0, "imu": 0.5, "microphone": 0.5}
PEAK_WINDOW_S = 1.0


@dataclass(frozen=True)
class VehicleState:
    speed_kmh: float | None
    speed_source: str | None
    lat: float | None
    lon: float | None
    gps_accuracy_m: float | None
    accel_g: float | None  # without gravity, assuming the unit is mounted level
    peak_accel_g: float | None  # largest value in the last second
    audio_peak: float | None
    is_simulated: bool  # true if any value above came from a non-real sensor


def dynamic_accel_g(accel: tuple[float, float, float]) -> float:
    x, y, z = accel
    return math.sqrt(x * x + y * y + (z - 1.0) ** 2)


class VehicleStateEstimator:
    def __init__(self, bus: EventBus, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._latest: dict[str, Sample] = {}
        self._accel: deque[tuple[float, float]] = deque()
        for name in MAX_AGE_S:
            bus.subscribe(sample_topic(name), self._handler(name))

    def _handler(self, name: str) -> Callable[[Sample], None]:
        def handle(sample: Sample) -> None:
            with self._lock:
                self._latest[name] = sample
                if name == "imu":
                    now = sample.t_monotonic
                    self._accel.append((now, dynamic_accel_g(sample.payload.accel_g)))
                    while self._accel[0][0] < now - PEAK_WINDOW_S:
                        self._accel.popleft()

        return handle

    def state(self) -> VehicleState:
        now = self._clock()
        with self._lock:
            fresh = {
                name: sample
                for name, sample in self._latest.items()
                if sample.valid and now - sample.t_monotonic <= MAX_AGE_S[name]
            }
            recent = [value for at, value in self._accel if now - at <= PEAK_WINDOW_S]
        obd, gps, imu, mic = (fresh.get(n) for n in ("obd", "gps", "imu", "microphone"))
        speed_from = "obd" if obd else "gps" if gps else None
        return VehicleState(
            speed_kmh=fresh[speed_from].payload.speed_kmh if speed_from else None,
            speed_source=speed_from,
            lat=gps.payload.lat if gps else None,
            lon=gps.payload.lon if gps else None,
            gps_accuracy_m=gps.payload.accuracy_m if gps else None,
            accel_g=dynamic_accel_g(imu.payload.accel_g) if imu else None,
            peak_accel_g=max(recent) if recent and imu else None,
            audio_peak=mic.payload.peak if mic else None,
            is_simulated=any(sample.mode != "real" for sample in fresh.values()),
        )
