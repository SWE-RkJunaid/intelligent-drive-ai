"""The one place that drives the buzzer, display and seat.

Modules declare conditions; only the most urgent one is sounded, so warnings never
talk over each other.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.core.clock import monotonic
from app.hal.types import Alert

log = logging.getLogger(__name__)

# Higher wins.
CRASH = 100
COLLISION_CRITICAL = 90
DROWSY_CRITICAL = 80
COLLISION_WARNING = 70
DROWSY_ALARM = 65
DROWSY_CHIME = 60
COLLISION_CAUTION = 50
HAZARD = 40
DROWSY_NOTICE = 35
SYSTEM = 30


@dataclass(frozen=True)
class Condition:
    alert: Alert
    priority: int
    pattern: str | None = None  # None shows without sound
    repeat_s: float | None = None
    vibrate: float | None = None


class AlertArbiter:
    def __init__(self, outputs: dict[str, Any], clock: Callable[[], float] = monotonic) -> None:
        self._outputs = outputs
        self._clock = clock
        self._lock = threading.RLock()
        self._active: dict[str, Condition] = {}
        self._announced: tuple[str, Condition] | None = None
        self._sounded_at = 0.0

    def set(self, key: str, condition: Condition) -> None:
        with self._lock:
            self._active[key] = condition
            self.tick()

    def clear(self, key: str) -> None:
        with self._lock:
            if self._active.pop(key, None) is not None:
                self.tick()

    def notify(self, alert: Alert, priority: int, pattern: str | None = None) -> None:
        """A one-off message. It is silent while something more urgent is active."""
        with self._lock:
            self._send("display", "show", alert)
            top = self._top()
            if pattern and (top is None or top[1].priority < priority):
                self._send("buzzer", "play", pattern, priority)

    def current(self) -> Alert | None:
        with self._lock:
            top = self._top()
            return top[1].alert if top else None

    def tick(self) -> None:
        with self._lock:
            top = self._top()
            if top is None:
                self._announced = None
                return
            now = self._clock()
            condition = top[1]
            changed = self._announced is None or (
                self._announced[0],
                self._announced[1].priority,
            ) != (top[0], condition.priority)
            repeat = condition.repeat_s is not None and now - self._sounded_at >= condition.repeat_s
            if changed:
                self._send("display", "show", condition.alert)
            if changed or repeat:
                self._announced, self._sounded_at = top, now
                if condition.pattern:
                    self._send("buzzer", "play", condition.pattern, condition.priority)
                if condition.vibrate:
                    self._send("haptic", "vibrate", condition.vibrate, 1.0)

    def _top(self) -> tuple[str, Condition] | None:
        return max(self._active.items(), key=lambda item: item[1].priority, default=None)

    def _send(self, output: str, method: str, *arguments: Any) -> None:
        device = self._outputs.get(output)
        if device is None:
            return
        try:
            getattr(device, method)(*arguments)
        except Exception:
            # A failed display must not stop the buzzer, and the other way round.
            log.exception("Output '%s' failed", output)
