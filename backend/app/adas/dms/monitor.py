"""Turn face measurements into a driver state and a warning level.

Levels: 0 none, 1 notice, 2 chime, 3 loud alarm, 4 alarm and seat vibration.
No face means "unknown", never "alert". Not a medical or fatigue diagnosis.
"""

import statistics
from collections import deque
from dataclasses import dataclass
from typing import Literal

DriverState = Literal["alert", "drowsy", "unknown"]

CALIBRATION_S = 3.0
DEFAULT_EAR = 0.28
EAR_RANGE = (0.2, 0.4)  # a baseline outside this is not believed
CLOSED_FRACTION = 0.7  # of the driver's open-eye baseline
CLOSED_NOTICE_S, CLOSED_ALARM_S, CLOSED_CRITICAL_S = 0.7, 1.2, 2.5
YAWN_MAR, YAWN_S, YAWN_WINDOW_S = 0.55, 1.5, 300.0
NOD_DEG, NOD_S = 15.0, 1.0
PERCLOS_WINDOW_S, PERCLOS_MIN_S, PERCLOS_LIMIT = 60.0, 20.0, 0.15
FACE_LOST_S = 3.0
MAX_STEP_S = 0.5


@dataclass(frozen=True)
class FaceObservation:
    ear: float  # eye aspect ratio: small when closed
    mar: float  # mouth aspect ratio: large when yawning
    pitch_deg: float  # positive when the head tips down


@dataclass(frozen=True)
class DriverStatus:
    state: DriverState
    level: int
    reason: str
    ear: float | None = None
    mar: float | None = None
    pitch_deg: float | None = None
    perclos: float | None = None
    eyes_closed_s: float = 0.0
    yawns: int = 0
    calibrated: bool = False


class DriverMonitor:
    def __init__(self) -> None:
        self._ears: list[float] = []
        self._pitches: list[float] = []
        self._calibrating_since: float | None = None
        self._baseline: tuple[float, float] | None = None  # EAR, pitch
        self._closed_since: float | None = None
        self._yawn_since: float | None = None
        self._yawn_counted = False
        self._nod_since: float | None = None
        self._lost_since: float | None = None
        self._yawns: deque[float] = deque()
        self._eyes: deque[tuple[float, float, bool]] = deque()  # at, duration, closed
        self._last: float | None = None

    def update(self, face: FaceObservation | None, now: float) -> DriverStatus:
        step = 0.0 if self._last is None else min(now - self._last, MAX_STEP_S)
        self._last = now
        if face is None:
            self._closed_since = self._yawn_since = self._nod_since = None
            if self._lost_since is None:
                self._lost_since = now
            lost = now - self._lost_since
            level = 1 if lost >= FACE_LOST_S else 0
            return DriverStatus(
                "unknown",
                level,
                "Driver not visible",
                yawns=len(self._yawns),
                calibrated=self._baseline is not None,
            )
        self._lost_since = None
        self._calibrate(face, now)
        base_ear, base_pitch = self._baseline or (DEFAULT_EAR, 0.0)

        closed = face.ear < base_ear * CLOSED_FRACTION
        self._closed_since = (self._closed_since or now) if closed else None
        closed_s = now - self._closed_since if closed else 0.0

        self._eyes.append((now, step, closed))
        while self._eyes and self._eyes[0][0] < now - PERCLOS_WINDOW_S:
            self._eyes.popleft()
        observed = sum(duration for _, duration, _ in self._eyes)
        perclos = None
        if observed >= PERCLOS_MIN_S:
            perclos = sum(d for _, d, shut in self._eyes if shut) / observed

        if face.mar > YAWN_MAR:
            self._yawn_since = self._yawn_since or now
            if not self._yawn_counted and now - self._yawn_since >= YAWN_S:
                self._yawns.append(now)
                self._yawn_counted = True
        else:
            self._yawn_since, self._yawn_counted = None, False
        while self._yawns and self._yawns[0] < now - YAWN_WINDOW_S:
            self._yawns.popleft()

        nodding = face.pitch_deg - base_pitch > NOD_DEG
        self._nod_since = (self._nod_since or now) if nodding else None
        nod_s = now - self._nod_since if nodding else 0.0

        findings = [(0, "No signs of drowsiness")]
        if closed_s >= CLOSED_CRITICAL_S or (nod_s >= NOD_S and closed_s >= CLOSED_ALARM_S):
            findings.append((4, "Eyes closed too long"))
        elif closed_s >= CLOSED_ALARM_S:
            findings.append((3, "Eyes closed"))
        elif closed_s >= CLOSED_NOTICE_S:
            findings.append((1, "Long blink"))
        if nod_s >= NOD_S:
            findings.append((3, "Head nodding"))
        if perclos is not None and perclos >= PERCLOS_LIMIT:
            findings.append((2, "Eyes closed often in the last minute"))
        if len(self._yawns) >= 3:
            findings.append((2, "Repeated yawning"))
        elif self._yawns and now - self._yawns[-1] < 10.0:
            findings.append((1, "Yawning"))
        level, reason = max(findings)
        return DriverStatus(
            "drowsy" if level >= 2 else "alert",
            level,
            reason,
            ear=round(face.ear, 3),
            mar=round(face.mar, 3),
            pitch_deg=round(face.pitch_deg - base_pitch, 1),
            perclos=None if perclos is None else round(perclos, 3),
            eyes_closed_s=round(closed_s, 1),
            yawns=len(self._yawns),
            calibrated=self._baseline is not None,
        )

    def _calibrate(self, face: FaceObservation, now: float) -> None:
        if self._baseline is not None:
            return
        if self._calibrating_since is None:
            self._calibrating_since = now
        self._ears.append(face.ear)
        self._pitches.append(face.pitch_deg)
        if now - self._calibrating_since >= CALIBRATION_S:
            ear = statistics.quantiles(self._ears, n=4)[2] if len(self._ears) > 3 else DEFAULT_EAR
            ear = min(max(ear, EAR_RANGE[0]), EAR_RANGE[1])
            self._baseline = (ear, statistics.median(self._pitches))
            self._ears.clear()
            self._pitches.clear()
