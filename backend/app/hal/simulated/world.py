"""One scripted world that every simulator reads, so sensors always agree."""

import threading
from collections.abc import Callable
from dataclasses import dataclass, replace

from app.core.clock import monotonic


@dataclass(frozen=True)
class WorldState:
    speed_kmh: float = 50.0
    accel_x_g: float = 0.0  # forward, gravity excluded
    accel_z_g: float = 0.0  # up, gravity excluded
    audio_rms: float = 0.08
    audio_peak: float = 0.15
    lead_distance_m: float = 30.0
    eyes_open: float = 1.0  # 0 closed, 1 open
    yawn: float = 0.0  # 0 none, 1 wide open
    head_pitch_deg: float = 0.0  # positive means nodding down


@dataclass(frozen=True)
class Scenario:
    name: str
    duration_s: float | None  # None runs until another scenario is chosen
    at: Callable[[float], WorldState]


def _ramp(t: float, start: float, end: float, first: float, last: float) -> float:
    fraction = min(max((t - start) / (end - start), 0.0), 1.0)
    return first + (last - first) * fraction


def _cruise(t: float) -> WorldState:
    # Triangle wave: the lead vehicle drifts between 27 m and 33 m.
    return WorldState(lead_distance_m=27.0 + 6.0 * abs((t / 10.0) % 2.0 - 1.0))


def _hard_brake(t: float) -> WorldState:
    speed = _ramp(t, 3.0, 5.0, 50.0, 20.0) if t < 7.0 else _ramp(t, 7.0, 10.0, 20.0, 50.0)
    distance = _ramp(t, 2.0, 5.0, 30.0, 8.0) if t < 6.0 else _ramp(t, 6.0, 10.0, 8.0, 30.0)
    braking = -0.42 if 3.0 <= t < 5.0 else 0.0
    return WorldState(speed_kmh=speed, accel_x_g=braking, lead_distance_m=distance)


def _pothole(t: float) -> WorldState:
    state = _cruise(t)
    if 3.0 <= t < 3.1:
        return replace(state, accel_z_g=1.8, audio_rms=0.3, audio_peak=0.45)
    if 3.1 <= t < 3.2:
        return replace(state, accel_z_g=-0.9, audio_rms=0.2, audio_peak=0.3)
    return state


def _drowsy(t: float) -> WorldState:
    state = _cruise(t)
    if 3.0 <= t < 6.0:
        return replace(state, eyes_open=_ramp(t, 3.0, 6.0, 1.0, 0.25))
    if 6.0 <= t < 9.0:
        return replace(state, eyes_open=0.05)
    if 10.0 <= t < 14.0:
        return replace(state, eyes_open=0.5, yawn=1.0)
    if 15.0 <= t < 18.0:
        return replace(state, eyes_open=0.1, head_pitch_deg=25.0)
    return state


def _crash(t: float) -> WorldState:
    if t < 3.0:
        return _cruise(t)
    state = WorldState(speed_kmh=_ramp(t, 3.0, 3.3, 50.0, 0.0), lead_distance_m=2.0)
    if t < 3.2:
        return replace(state, accel_x_g=-6.0, audio_rms=0.8, audio_peak=0.98)
    return state


SCENARIOS = {
    scenario.name: scenario
    for scenario in (
        Scenario("cruise", None, _cruise),
        Scenario("hard_brake", 12.0, _hard_brake),
        Scenario("pothole", 8.0, _pothole),
        Scenario("drowsy", 20.0, _drowsy),
        Scenario("crash", 30.0, _crash),
    )
}


@dataclass(frozen=True)
class Snapshot:
    scenario: str
    elapsed_s: float
    odometer_m: float
    state: WorldState
    lead_rel_speed_mps: float


class ScenarioPlayer:
    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._scenario = SCENARIOS["cruise"]
        self._started = self._last = clock()
        self._speed_kmh = self._scenario.at(0.0).speed_kmh
        self._odometer_m = 0.0

    def play(self, name: str) -> None:
        scenario = SCENARIOS[name]
        with self._lock:
            self._scenario = scenario
            self._started = self._clock()

    def snapshot(self) -> Snapshot:
        with self._lock:
            now = self._clock()
            elapsed = now - self._started
            duration = self._scenario.duration_s
            if duration is not None and elapsed >= duration:
                self._scenario, self._started, elapsed = SCENARIOS["cruise"], now, 0.0
            state = self._scenario.at(elapsed)
            self._odometer_m += self._speed_kmh / 3.6 * (now - self._last)
            self._last, self._speed_kmh = now, state.speed_kmh
            later = self._scenario.at(elapsed + 0.05)
            rel_speed = (later.lead_distance_m - state.lead_distance_m) / 0.05
            return Snapshot(self._scenario.name, elapsed, self._odometer_m, state, rel_speed)
