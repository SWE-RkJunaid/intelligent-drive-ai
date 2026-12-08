"""Contracts every driver implements.

There is deliberately no interface that can steer, accelerate or brake, and the
OBD-II contract can only be read.

Constructors must not touch hardware: open it in ``start``. Each sensor adapter is
used by one thread only.
"""

from abc import ABC, abstractmethod
from typing import Any, ClassVar

from app.core.clock import monotonic, utc_ms
from app.hal.types import Alert, Mode, Sample, SensorInfo


class _Adapter:
    mode: ClassVar[Mode]
    driver: ClassVar[str]

    def __init__(self, name: str) -> None:
        self.name = name

    def info(self) -> SensorInfo:
        return SensorInfo(id=self.name, kind=self.name, mode=self.mode, driver=self.driver)

    def start(self) -> None:
        """Acquire the device. Raise if it is unavailable."""

    def stop(self) -> None:
        """Release the device. Must be safe to call after a failed start."""


class SensorAdapter(_Adapter, ABC):
    @abstractmethod
    def sample(self) -> Any | None:
        """Return one payload, None if nothing new, or raise on a device fault."""

    def read(self) -> Sample | None:
        payload = self.sample()
        if payload is None:
            return None
        valid = getattr(payload, "has_fix", True)
        return Sample(monotonic(), utc_ms(), self.mode, valid, payload)


class BuzzerAdapter(_Adapter, ABC):
    @abstractmethod
    def play(self, pattern: str, priority: int = 0) -> None: ...


class DisplayAdapter(_Adapter, ABC):
    @abstractmethod
    def show(self, alert: Alert) -> None: ...


class HapticAdapter(_Adapter, ABC):
    """A warning device in the seat. It is not a vehicle actuator."""

    @abstractmethod
    def vibrate(self, level: float, duration_s: float) -> None: ...
