"""Outputs that only record what they were asked to do."""

import logging
from collections import deque
from dataclasses import asdict

from app.core.event_bus import EventBus
from app.hal.interfaces import BuzzerAdapter, DisplayAdapter, HapticAdapter
from app.hal.types import Alert

log = logging.getLogger(__name__)


class SimulatedBuzzer(BuzzerAdapter):
    mode = "simulated"
    driver = "simulated.buzzer"

    def __init__(self, name: str, bus: EventBus) -> None:
        super().__init__(name)
        self.history: deque[tuple[str, int]] = deque(maxlen=50)

    def play(self, pattern: str, priority: int = 0) -> None:
        self.history.append((pattern, priority))
        log.info("Simulated buzzer: %s (priority %d)", pattern, priority)


class SimulatedDisplay(DisplayAdapter):
    """Publishes alerts so that connected dashboards can render them."""

    mode = "simulated"
    driver = "simulated.display"

    def __init__(self, name: str, bus: EventBus) -> None:
        super().__init__(name)
        self._bus = bus

    def show(self, alert: Alert) -> None:
        self._bus.publish("alert", asdict(alert))


class SimulatedHaptic(HapticAdapter):
    mode = "simulated"
    driver = "simulated.haptic"

    def __init__(self, name: str, bus: EventBus) -> None:
        super().__init__(name)
        self.history: deque[tuple[float, float]] = deque(maxlen=50)

    def vibrate(self, level: float, duration_s: float) -> None:
        self.history.append((level, duration_s))
        log.info("Simulated seat vibration: level %.1f for %.1f s", level, duration_s)
