"""Decides whether an impact was a crash. Pure logic: no threads, no devices.

An impact on the accelerometer is required. It is confirmed by a speed drop or a loud
noise close to it in time, or on its own if it is severe. Requiring every signal would
miss crashes in which a sensor fails. Thresholds are starting values, not validated.
"""

from collections import deque
from dataclasses import dataclass
from typing import Literal

from app.core.config import CrashSettings


@dataclass(frozen=True)
class Evidence:
    signals: tuple[str, ...]  # "impact", "speed_drop", "audio"
    peak_g: float
    speed_before_kmh: float | None
    speed_after_kmh: float | None
    audio_peak: float | None
    is_simulated: bool  # true if any signal that was looked at was not real


@dataclass(frozen=True)
class Verdict:
    kind: Literal["confirmed", "upgraded", "dismissed"]
    severity: Literal["warning", "critical"]
    evidence: Evidence


class CrashDetector:
    def __init__(self, config: CrashSettings) -> None:
        self._config = config
        self._speed: deque[tuple[float, float, bool]] = deque()
        self._audio: deque[tuple[float, float, bool]] = deque()
        self._impact_at: float | None = None
        self._peak_g = 0.0
        self._impact_simulated = False
        self._reported: str | None = None  # severity already announced for this impact

    def add_speed(self, speed_kmh: float | None, at: float, simulated: bool) -> None:
        if speed_kmh is not None:
            self._remember(self._speed, speed_kmh, at, simulated)

    def add_audio(self, peak: float, at: float, simulated: bool) -> None:
        self._remember(self._audio, peak, at, simulated)

    def add_impact(self, accel_g: float, at: float, simulated: bool) -> None:
        """``accel_g`` is the acceleration without gravity."""
        if accel_g < self._config.impact_g:
            return
        if self._impact_at is None:
            self._impact_at, self._peak_g, self._impact_simulated = at, accel_g, simulated
            self._reported = None
        else:
            self._peak_g = max(self._peak_g, accel_g)
            self._impact_simulated |= simulated

    def evaluate(self, now: float) -> Verdict | None:
        """Return a verdict when something changes, otherwise None."""
        if self._impact_at is None:
            return None
        window = self._config.window_s
        evidence = self._evidence(self._impact_at)
        severe = self._peak_g >= self._config.severe_g
        confirmed = severe or len(evidence.signals) > 1
        severity = "critical" if severe or len(evidence.signals) == 3 else "warning"
        verdict = None
        if confirmed and self._reported is None:
            verdict = Verdict("confirmed", severity, evidence)
            self._reported = severity
        elif confirmed and severity == "critical" and self._reported == "warning":
            verdict = Verdict("upgraded", severity, evidence)
            self._reported = severity
        if now - self._impact_at > window:
            if self._reported is None:
                verdict = Verdict("dismissed", severity, evidence)
            self._impact_at = None
        return verdict

    def _evidence(self, impact_at: float) -> Evidence:
        window = self._config.window_s
        before = [(v, s) for t, v, s in self._speed if impact_at - window <= t <= impact_at]
        after = [(v, s) for t, v, s in self._speed if impact_at < t <= impact_at + window]
        audio = [(v, s) for t, v, s in self._audio if abs(t - impact_at) <= window]
        speed_before = max((v for v, _ in before), default=None)
        speed_after = min((v for v, _ in after), default=None)
        loudest = max((v for v, _ in audio), default=None)

        signals = ["impact"]
        if (
            speed_before is not None
            and speed_after is not None
            and speed_before - speed_after >= self._config.speed_drop_kmh
        ):
            signals.append("speed_drop")
        if loudest is not None and loudest >= self._config.audio_peak:
            signals.append("audio")
        return Evidence(
            signals=tuple(signals),
            peak_g=round(self._peak_g, 2),
            speed_before_kmh=None if speed_before is None else round(speed_before, 1),
            speed_after_kmh=None if speed_after is None else round(speed_after, 1),
            audio_peak=None if loudest is None else round(loudest, 2),
            is_simulated=self._impact_simulated or any(s for _, s in before + after + audio),
        )

    def _remember(
        self, history: deque[tuple[float, float, bool]], value: float, at: float, simulated: bool
    ) -> None:
        history.append((at, value, simulated))
        # Keep enough to look both sides of an impact.
        while history and history[0][0] < at - 3 * self._config.window_s:
            history.popleft()
