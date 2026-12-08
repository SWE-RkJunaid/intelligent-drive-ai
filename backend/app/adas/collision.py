"""Time to collision and staged warnings. Advisory only: nothing here controls the vehicle.

Camera tracks are given a distance from geometry. A radar target at the same bearing
replaces that distance. Radar targets without a camera match are assessed too.
"""

import itertools
import math
from dataclasses import dataclass, field
from typing import Literal

from app.adas.distance import estimate_distance
from app.core.config import CameraSettings, CollisionSettings
from app.hal.types import RadarTarget
from app.vision.types import Track

Stage = Literal["unavailable", "none", "caution", "warning", "critical"]
STAGES: tuple[Stage, ...] = ("none", "caution", "warning", "critical")

AZIMUTH_GATE_DEG = 5.0
RANGE_GATE = (0.5, 2.0)  # radar range relative to the camera estimate
MIN_SAMPLES = 5  # before a closing speed is trusted
MIN_CLOSING_MPS = 0.5
FORGET_AFTER_S = 1.0
ESCALATE_FRAMES = 3
RELEASE_FRAMES = 8
HYSTERESIS_S = 0.5
MOVING_KMH = 5.0
TAILGATE_HEADWAY_S = 1.0
TAILGATE_MIN_KMH = 20.0


class RangeFilter:
    """Constant-velocity Kalman filter on distance. Velocity is positive when opening."""

    def __init__(self, distance: float, at: float, noise_m: float) -> None:
        self.distance, self.velocity, self.at = distance, 0.0, at
        self.samples = 1
        self._p = [noise_m**2, 0.0, 0.0, 100.0]  # covariance, row by row

    def update(self, measured: float, at: float, noise_m: float, accel_noise: float = 3.0):
        dt = at - self.at
        if dt <= 0:
            return
        p00, p01, p10, p11 = self._p
        q = accel_noise**2
        p00 += dt * (p01 + p10) + dt * dt * p11 + q * dt**4 / 4
        p01 += dt * p11 + q * dt**3 / 2
        p10 += dt * p11 + q * dt**3 / 2
        p11 += q * dt * dt
        predicted = self.distance + self.velocity * dt
        residual = measured - predicted
        s = p00 + noise_m**2
        k0, k1 = p00 / s, p10 / s
        self.distance = predicted + k0 * residual
        self.velocity += k1 * residual
        self._p = [(1 - k0) * p00, (1 - k0) * p01, p10 - k1 * p00, p11 - k1 * p01]
        self.at = at
        self.samples += 1

    @property
    def ttc_s(self) -> float | None:
        if self.samples < MIN_SAMPLES or -self.velocity < MIN_CLOSING_MPS:
            return None
        return max(self.distance, 0.0) / -self.velocity


@dataclass(frozen=True)
class Measurement:
    key: str
    name: str
    distance_m: float
    lateral_m: float
    at: float
    source: Literal["camera", "radar", "camera+radar"]
    low_confidence: bool
    track_id: int | None = None


@dataclass(frozen=True)
class Assessment:
    key: str
    track_id: int | None
    name: str
    distance_m: float
    closing_mps: float | None
    ttc_s: float | None
    in_path: bool
    source: str
    low_confidence: bool


@dataclass(frozen=True)
class CollisionState:
    stage: Stage
    objects: tuple[Assessment, ...] = ()
    threat: Assessment | None = None
    headway_s: float | None = None
    tailgating: bool = False
    calibrated: bool = False
    is_simulated: bool = False


def camera_measurements(
    tracks: tuple[Track, ...],
    frame_size: tuple[int, int],
    at: float,
    camera: CameraSettings,
    heights: dict[str, float],
    radar: tuple[RadarTarget, ...] = (),
) -> tuple[list[Measurement], list[RadarTarget]]:
    """Return measurements for the tracks and the radar targets left unmatched."""
    free = list(radar)
    measurements = []
    for track in tracks:
        if track.name not in heights:
            continue
        estimate = estimate_distance(track.xyxy, heights[track.name], frame_size, camera)
        low, high = (estimate.distance_m * factor for factor in RANGE_GATE)
        matches = [
            target
            for target in free
            if abs(target.azimuth_deg - estimate.azimuth_deg) <= AZIMUTH_GATE_DEG
            and low <= target.range_m <= high
        ]
        distance, lateral, source = estimate.distance_m, estimate.lateral_m, "camera"
        low_confidence = estimate.low_confidence
        if matches:
            target = min(matches, key=lambda t: abs(t.range_m - estimate.distance_m))
            free.remove(target)
            distance, source, low_confidence = target.range_m, "camera+radar", False
            lateral = distance * math.sin(math.radians(estimate.azimuth_deg))
        measurements.append(
            Measurement(
                f"c{track.id}",
                track.name,
                distance,
                lateral,
                at,
                source,
                low_confidence,
                track.id,
            )
        )
    return measurements, free


@dataclass
class _Radar:
    key: str
    range_m: float
    azimuth_deg: float
    at: float


@dataclass
class CollisionAssessor:
    config: CollisionSettings
    _filters: dict[str, RangeFilter] = field(default_factory=dict)
    _latest: dict[str, Measurement] = field(default_factory=dict)
    _radar: list[_Radar] = field(default_factory=list)
    _stage: int = 0
    _pending: int = 0
    _count: int = 0
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    def radar_measurements(
        self, targets: list[RadarTarget] | tuple[RadarTarget, ...], at: float
    ) -> list[Measurement]:
        """Give unmatched radar targets a stable key from scan to scan."""
        self._radar = [r for r in self._radar if at - r.at <= FORGET_AFTER_S]
        free = list(self._radar)
        measurements = []
        for target in targets:
            near = [
                r
                for r in free
                if abs(r.azimuth_deg - target.azimuth_deg) <= AZIMUTH_GATE_DEG
                and abs(r.range_m - target.range_m) <= 3.0
            ]
            if near:
                known = min(near, key=lambda r: abs(r.range_m - target.range_m))
                free.remove(known)
            else:
                known = _Radar(f"r{next(self._ids)}", 0, 0, at)
                self._radar.append(known)
            known.range_m, known.azimuth_deg, known.at = target.range_m, target.azimuth_deg, at
            measurements.append(
                Measurement(
                    known.key,
                    "UNKNOWN",
                    target.range_m,
                    target.range_m * math.sin(math.radians(target.azimuth_deg)),
                    at,
                    "radar",
                    False,
                )
            )
        return measurements

    def update(
        self,
        measurements: list[Measurement],
        now: float,
        *,
        speed_kmh: float | None,
        available: bool,
        is_simulated: bool,
        calibrated: bool = False,
    ) -> CollisionState:
        for item in measurements:
            # Radar range is far steadier than a distance from box height.
            noise = 0.3 if "radar" in item.source else max(0.5, 0.08 * item.distance_m)
            tracked = self._filters.get(item.key)
            if tracked is None:
                self._filters[item.key] = RangeFilter(item.distance_m, item.at, noise)
            else:
                tracked.update(item.distance_m, item.at, noise)
            self._latest[item.key] = item
        for key in [k for k, m in self._latest.items() if now - m.at > FORGET_AFTER_S]:
            del self._latest[key], self._filters[key]

        if not available:
            self._stage = self._count = self._pending = 0
            return CollisionState("unavailable", calibrated=calibrated, is_simulated=is_simulated)

        objects = tuple(self._assess(key, item) for key, item in sorted(self._latest.items()))
        in_path = [o for o in objects if o.in_path]
        closing = [o for o in in_path if o.ttc_s is not None]
        threat = min(closing, key=lambda o: o.ttc_s, default=None)
        wanted = self._stage_for(threat.ttc_s if threat else None)
        if speed_kmh is not None and speed_kmh < MOVING_KMH:
            wanted = min(wanted, 1)  # standing still: do not sound alarms
        self._advance(wanted)

        headway = None
        if in_path and speed_kmh is not None and speed_kmh >= TAILGATE_MIN_KMH:
            headway = min(o.distance_m for o in in_path) / (speed_kmh / 3.6)
        tailgating = headway is not None and headway < TAILGATE_HEADWAY_S
        stage = max(self._stage, 1 if tailgating else 0)
        return CollisionState(
            STAGES[stage],
            objects,
            threat,
            None if headway is None else round(headway, 2),
            tailgating,
            calibrated,
            is_simulated,
        )

    def _assess(self, key: str, item: Measurement) -> Assessment:
        tracked = self._filters[key]
        closing = -tracked.velocity if tracked.samples >= MIN_SAMPLES else None
        ttc = tracked.ttc_s
        return Assessment(
            key=key,
            track_id=item.track_id,
            name=item.name,
            distance_m=round(tracked.distance, 1),
            closing_mps=None if closing is None else round(closing, 1),
            ttc_s=None if ttc is None else round(ttc, 2),
            in_path=abs(item.lateral_m) <= self.config.corridor_half_width_m,
            source=item.source,
            low_confidence=item.low_confidence,
        )

    def _stage_for(self, ttc: float | None) -> int:
        if ttc is None:
            return 0
        limits = (self.config.ttc_caution_s, self.config.ttc_warning_s, self.config.ttc_critical_s)
        stage = 0
        for level, limit in enumerate(limits, start=1):
            # Leaving a stage needs a margin above its limit.
            if ttc <= limit + (HYSTERESIS_S if self._stage >= level else 0.0):
                stage = level
        return stage

    def _advance(self, wanted: int) -> None:
        """Require several frames in a row before the stage changes."""
        if wanted == self._stage:
            self._count = 0
            return
        rising = wanted > self._stage
        if (wanted > self._stage) != (self._pending > self._stage):
            self._count = 0
        self._pending = wanted
        self._count += 1
        if self._count >= (ESCALATE_FRAMES if rising else RELEASE_FRAMES):
            self._stage, self._count = wanted, 0
