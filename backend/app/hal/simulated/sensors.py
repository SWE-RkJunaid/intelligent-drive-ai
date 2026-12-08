"""Simulated radar, GPS, IMU, OBD-II and microphone, driven by the scenario player."""

import math
import random

from app.hal.interfaces import SensorAdapter
from app.hal.simulated.world import ScenarioPlayer
from app.hal.types import AudioLevel, GpsFix, ImuReading, ObdReading, RadarScan, RadarTarget

METRES_PER_DEGREE = 111_320.0
# A closed demonstration loop (lat, lon).
DEMO_ROUTE = (
    (23.7500, 90.3900),
    (23.7600, 90.3900),
    (23.7600, 90.4000),
    (23.7500, 90.4000),
)


class _Simulated(SensorAdapter):
    mode = "simulated"

    def __init__(self, name: str, player: ScenarioPlayer, seed: int = 0) -> None:
        super().__init__(name)
        self._player = player
        self._random = random.Random(seed)

    def _noise(self, scale: float) -> float:
        return self._random.gauss(0.0, scale)


class SimulatedRadar(_Simulated):
    driver = "simulated.radar"

    def sample(self) -> RadarScan:
        snapshot = self._player.snapshot()
        target = RadarTarget(
            range_m=max(0.0, snapshot.state.lead_distance_m + self._noise(0.1)),
            azimuth_deg=self._noise(0.3),
            rel_speed_mps=snapshot.lead_rel_speed_mps,
        )
        return RadarScan((target,))


def position_on_route(
    route: tuple[tuple[float, float], ...], distance_m: float
) -> tuple[float, float, float]:
    """Latitude, longitude and heading after travelling distance_m around a closed route."""
    legs = []
    for start, end in zip(route, route[1:] + route[:1], strict=True):
        north = (end[0] - start[0]) * METRES_PER_DEGREE
        east = (end[1] - start[1]) * METRES_PER_DEGREE * math.cos(math.radians(start[0]))
        legs.append((start, end, math.hypot(north, east), math.atan2(east, north)))
    remaining = distance_m % sum(leg[2] for leg in legs)
    for start, end, length, bearing in legs:
        if remaining <= length:
            fraction = remaining / length
            return (
                start[0] + (end[0] - start[0]) * fraction,
                start[1] + (end[1] - start[1]) * fraction,
                math.degrees(bearing) % 360.0,
            )
        remaining -= length
    return (*route[0], 0.0)


class SimulatedGps(_Simulated):
    driver = "simulated.gps"

    def sample(self) -> GpsFix:
        snapshot = self._player.snapshot()
        lat, lon, heading = position_on_route(DEMO_ROUTE, snapshot.odometer_m)
        return GpsFix(
            lat=lat,
            lon=lon,
            speed_kmh=max(0.0, snapshot.state.speed_kmh + self._noise(0.4)),
            heading_deg=heading,
            accuracy_m=3.0,
        )


class SimulatedImu(_Simulated):
    driver = "simulated.imu"

    def sample(self) -> ImuReading:
        state = self._player.snapshot().state
        return ImuReading(
            accel_g=(
                state.accel_x_g + self._noise(0.01),
                self._noise(0.01),
                1.0 + state.accel_z_g + self._noise(0.01),
            ),
            gyro_dps=(self._noise(0.2), self._noise(0.2), self._noise(0.2)),
        )


class SimulatedObd(_Simulated):
    driver = "simulated.obd"

    def sample(self) -> ObdReading:
        state = self._player.snapshot().state
        return ObdReading(
            speed_kmh=round(state.speed_kmh),  # OBD-II reports whole km/h
            rpm=800.0 + state.speed_kmh * 35.0,
            throttle_pct=0.0 if state.accel_x_g < -0.05 else state.speed_kmh * 0.4,
        )


class SimulatedMicrophone(_Simulated):
    driver = "simulated.microphone"

    def sample(self) -> AudioLevel:
        state = self._player.snapshot().state
        jitter = abs(self._noise(0.01))
        return AudioLevel(
            rms=min(1.0, state.audio_rms + jitter), peak=min(1.0, state.audio_peak + jitter)
        )
