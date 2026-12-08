"""Where an SOS goes. Only a mock exists: nothing leaves the device.

A real channel would implement Dispatcher with ``real = True``. The SOS service never
gives a real channel an incident that involves simulated or recorded data.
"""

import logging
from collections import deque
from typing import Any, ClassVar, Protocol

log = logging.getLogger(__name__)


class Dispatcher(Protocol):
    name: ClassVar[str]
    real: ClassVar[bool]

    def send(self, payload: dict[str, Any]) -> None:
        """Deliver the payload, or raise so that it is retried."""


class MockDispatcher:
    name = "mock"
    real = False

    def __init__(self) -> None:
        self.sent: deque[dict[str, Any]] = deque(maxlen=20)

    def send(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)
        # The payload holds a position, so only the incident ID is logged.
        log.warning("MOCK SOS %s: nothing was sent to anyone", payload["incident_id"])
