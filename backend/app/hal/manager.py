"""One polling thread per sensor, plus a supervisor that watches them.

A failed adapter is closed and rebuilt with increasing delays. A thread stuck inside
a driver call cannot be killed, so it is abandoned and replaced, a limited number
of times. A real sensor is never replaced by a simulated one.
"""

import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from app.core.clock import monotonic
from app.core.event_bus import EventBus
from app.hal.interfaces import SensorAdapter
from app.hal.types import HealthState, Sample, SensorInfo

log = logging.getLogger(__name__)

MAX_ABANDONED_THREADS = 3
SENSOR_STATE_TOPIC = "sensor.state"


def sample_topic(name: str) -> str:
    return f"sample.{name}"


@dataclass(frozen=True)
class SensorStatus:
    info: SensorInfo
    state: HealthState
    rate_hz: float
    measured_hz: float
    last_sample_age_ms: int | None
    restarts: int
    error: str | None


class SensorWorker:
    def __init__(
        self,
        factory: Callable[[], SensorAdapter],
        rate_hz: float,
        bus: EventBus,
        *,
        backoff_s: tuple[float, float] = (0.5, 5.0),
    ) -> None:
        self._factory = factory
        self.info = factory().info()
        self.rate_hz = rate_hz
        self._bus = bus
        self._backoff = backoff_s
        self.stale_after_s = max(0.5, 3.0 / rate_hz)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._latest: Sample | None = None
        self._times: deque[float] = deque(maxlen=50)
        self._error: str | None = None
        self._busy_since: float | None = None
        self._restarts = 0
        self._abandoned = 0

    def start(self) -> None:
        with self._lock:
            self._spawn()

    def _spawn(self) -> None:
        self._stop = threading.Event()
        self._busy_since = None
        self._thread = threading.Thread(
            target=self._run, args=(self._stop,), name=f"sensor-{self.info.id}", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        with self._lock:
            self._stop.set()
            thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _call(self, stop: threading.Event, function: Callable[[], object]) -> object:
        """Run a driver call while recording that this thread is inside it."""
        with self._lock:
            if not stop.is_set():
                self._busy_since = monotonic()
        try:
            return function()
        finally:
            with self._lock:
                if not stop.is_set():
                    self._busy_since = None

    def _run(self, stop: threading.Event) -> None:
        delay = self._backoff[0]
        period = 1.0 / self.rate_hz
        while not stop.is_set():
            adapter = None
            try:
                adapter = self._factory()
                self._call(stop, adapter.start)
                due = monotonic()
                while not stop.is_set():
                    sample = self._call(stop, adapter.read)
                    if sample is not None and self._accept(stop, sample):
                        delay = self._backoff[0]
                        self._bus.publish(sample_topic(self.info.id), sample)
                    due = max(due + period, monotonic())  # never try to catch up
                    stop.wait(due - monotonic())
            except Exception as error:
                with self._lock:
                    if not stop.is_set():
                        self._error = str(error) or type(error).__name__
                        self._restarts += 1
                log.warning("Sensor %s failed: %s", self.info.id, error)
            finally:
                if adapter is not None:
                    try:
                        adapter.stop()
                    except Exception:
                        log.exception("Sensor %s did not stop cleanly", self.info.id)
            stop.wait(delay)
            delay = min(delay * 2, self._backoff[1])

    def _accept(self, stop: threading.Event, sample: Sample) -> bool:
        with self._lock:
            if stop.is_set():  # this thread was abandoned or shut down
                return False
            self._latest = sample
            self._times.append(sample.t_monotonic)
            self._error = None
            return True

    def restart_if_stalled(self, stall_after_s: float) -> bool:
        with self._lock:
            since = self._busy_since
            if self._stop.is_set() or since is None or monotonic() - since < stall_after_s:
                return False
            self._stop.set()
            self._busy_since = None
            self._restarts += 1
            self._abandoned += 1
            self._error = "Driver stopped responding"
            if self._abandoned <= MAX_ABANDONED_THREADS:
                self._spawn()
            else:
                self._error = "Driver stopped responding repeatedly; restart the application"
        log.error("Sensor %s: %s", self.info.id, self._error)
        return True

    def latest(self) -> Sample | None:
        with self._lock:
            return self._latest

    def status(self) -> SensorStatus:
        with self._lock:
            sample, error, times = self._latest, self._error, list(self._times)
            restarts = self._restarts
        now = monotonic()
        age = None if sample is None else now - sample.t_monotonic
        if error or age is None or age > self.stale_after_s * 3:
            state: HealthState = "offline"
        elif age > self.stale_after_s or not sample.valid:
            state = "degraded"
        else:
            state = "ok"
        span = times[-1] - times[0] if len(times) > 1 else 0.0
        measured = (len(times) - 1) / span if span > 0 and state != "offline" else 0.0
        return SensorStatus(
            info=self.info,
            state=state,
            rate_hz=self.rate_hz,
            measured_hz=round(measured, 1),
            last_sample_age_ms=None if age is None else int(age * 1000),
            restarts=restarts,
            error=error,
        )


class SensorManager:
    def __init__(
        self,
        factories: dict[str, Callable[[], SensorAdapter]],
        rates_hz: dict[str, float],
        bus: EventBus,
        *,
        check_every_s: float = 0.5,
        stall_after_s: float = 5.0,
        startup_grace_s: float = 3.0,
    ) -> None:
        self._bus = bus
        self.workers = {
            name: SensorWorker(factory, rates_hz[name], bus) for name, factory in factories.items()
        }
        self._check_every = check_every_s
        self._stall_after = stall_after_s
        self._grace = startup_grace_s
        self._reported: dict[str, HealthState] = {}
        self._started = 0.0
        self._stop = threading.Event()
        self._supervisor = threading.Thread(
            target=self._supervise, name="sensor-supervisor", daemon=True
        )

    def start(self) -> None:
        self._started = monotonic()
        for worker in self.workers.values():
            worker.start()
        self._supervisor.start()

    def stop(self) -> None:
        self._stop.set()
        if self._supervisor.is_alive():
            self._supervisor.join(2.0)
        for worker in self.workers.values():
            worker.stop()

    def _supervise(self) -> None:
        while not self._stop.wait(self._check_every):
            try:
                self.check()
            except Exception:
                log.exception("Sensor supervision failed")

    def check(self) -> None:
        """Restart stalled workers and announce sensors going offline or recovering."""
        starting = monotonic() - self._started < self._grace
        for name, worker in self.workers.items():
            worker.restart_if_stalled(self._stall_after)
            status = worker.status()
            previous = self._reported.get(name)
            if status.state == previous or (previous is None and starting and status.state != "ok"):
                continue
            self._reported[name] = status.state
            self._bus.publish(SENSOR_STATE_TOPIC, (previous, status))

    def latest(self, name: str) -> Sample | None:
        worker = self.workers.get(name)
        return None if worker is None else worker.latest()

    def statuses(self) -> list[SensorStatus]:
        return [worker.status() for worker in self.workers.values()]
