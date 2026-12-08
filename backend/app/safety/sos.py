"""Watches for crashes and runs the SOS countdown.

States: countdown -> cancelled, or countdown -> dispatching -> sent. A failed send is
"queued" and retried. The server owns the countdown, so it runs without any screen.
"""

import json
import logging
import queue
import threading
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from app.core.clock import monotonic, utc_ms
from app.core.config import Settings
from app.core.event_bus import EventBus
from app.fusion.vehicle_state import VehicleState, VehicleStateEstimator, dynamic_accel_g
from app.hal.manager import sample_topic
from app.hal.types import Alert, Sample
from app.safety import alerts
from app.safety.alerts import AlertArbiter, Condition
from app.safety.crash import CrashDetector, Evidence, Verdict
from app.safety.dispatch import Dispatcher, MockDispatcher
from app.safety.services import ServiceFinder, ServiceResult
from app.storage.repositories import EventRepository, SosRepository

log = logging.getLogger(__name__)

EVENT_TOPIC = "event.recorded"
RETRY_S = (5.0, 60.0)  # first and longest wait


class TooLate(Exception):
    """The countdown has already ended."""


@dataclass(frozen=True)
class Position:
    lat: float
    lon: float
    accuracy_m: float | None
    at: float  # monotonic
    is_simulated: bool


@dataclass
class Incident:
    id: str
    event_id: str
    trigger: str  # "crash" or "manual"
    severity: str
    state: str
    created_at: int
    countdown_ends_at: int
    deadline: float  # monotonic
    position: dict[str, Any] | None
    evidence: dict[str, Any] | None
    is_simulated: bool
    services: ServiceResult = field(default_factory=lambda: ServiceResult("pending"))
    attempts: int = 0
    next_try: float = 0.0
    dispatch_id: str | None = None


class SosService:
    def __init__(
        self,
        settings: Settings,
        bus: EventBus,
        vehicle: VehicleStateEstimator,
        arbiter: AlertArbiter,
        events: EventRepository,
        incidents: SosRepository,
        finder: ServiceFinder,
        trip_id: str,
        mock: MockDispatcher | None = None,
        real: Dispatcher | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._settings = settings
        self._bus = bus
        self._vehicle = vehicle
        self._arbiter = arbiter
        self._events = events
        self._incidents = incidents
        self._finder = finder
        self._trip_id = trip_id
        self.mock = mock or MockDispatcher()
        self._real = real
        self._clock = clock

        self._detector = CrashDetector(settings.crash)
        self._detector_lock = threading.Lock()
        self._verdicts: queue.SimpleQueue[Verdict] = queue.SimpleQueue()
        self._position: Position | None = None
        self._lock = threading.RLock()
        self._open: dict[str, Incident] = {}  # counting down, sending or queued
        self._latest: Incident | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="sos", daemon=True)

        bus.subscribe(sample_topic("imu"), self._on_imu)
        bus.subscribe(sample_topic("microphone"), self._on_audio)
        bus.subscribe(sample_topic("gps"), self._on_gps)

    def start(self) -> None:
        # A countdown cut off by a restart is not resumed; say so rather than hide it.
        for incident_id in self._incidents.interrupt_open():
            self._events.add(
                type="system",
                severity="warning",
                is_simulated=self._settings.simulation,
                trip_id=self._trip_id,
                details={
                    "message": "An SOS was interrupted by a restart and was not sent",
                    "incident_id": incident_id,
                },
            )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(3.0)

    # --- sensor callbacks: quick, and they never touch the database ------------

    def _on_imu(self, sample: Sample) -> None:
        vehicle = self._vehicle.state()
        simulated = sample.mode != "real"
        at = sample.t_monotonic
        with self._detector_lock:
            self._detector.add_speed(vehicle.speed_kmh, at, simulated or vehicle.is_simulated)
            self._detector.add_impact(dynamic_accel_g(sample.payload.accel_g), at, simulated)
            self._evaluate(at)

    def _on_audio(self, sample: Sample) -> None:
        with self._detector_lock:
            self._detector.add_audio(sample.payload.peak, sample.t_monotonic, sample.mode != "real")

    def _on_gps(self, sample: Sample) -> None:
        if sample.valid:
            fix = sample.payload
            # Remembered because a crash can take the receiver with it.
            self._position = Position(
                fix.lat, fix.lon, fix.accuracy_m, sample.t_monotonic, sample.mode != "real"
            )

    def _evaluate(self, now: float) -> None:
        verdict = self._detector.evaluate(now)
        if verdict:
            self._verdicts.put(verdict)

    # --- worker ----------------------------------------------------------------

    def _run(self) -> None:
        while not self._stop.wait(0.05):
            try:
                self.step(self._clock())
            except Exception:
                log.exception("SOS step failed")
                self._stop.wait(0.5)

    def step(self, now: float) -> None:
        with self._detector_lock:
            self._evaluate(now)  # still decides if the accelerometer stops reporting
        while not self._verdicts.empty():
            self._handle(self._verdicts.get())
        with self._lock:
            due = [
                incident
                for incident in self._open.values()
                if (incident.state == "countdown" and now >= incident.deadline)
                or (incident.state == "queued" and now >= incident.next_try)
            ]
            for incident in due:
                incident.state = "dispatching"  # from here a cancel is too late
        for incident in due:
            self._dispatch(incident)

    def _handle(self, verdict: Verdict) -> None:
        evidence = verdict.evidence
        if verdict.kind == "dismissed":
            self._record_event(
                "info",
                evidence.is_simulated,
                {"message": "Hard impact, not confirmed as a crash", **asdict(evidence)},
            )
            return
        with self._lock:
            counting = self._counting()
            if counting is None:
                self._open_incident("crash", verdict.severity, evidence)
                return
            if verdict.severity == "critical":
                counting.severity = "critical"
            counting.evidence = asdict(evidence)
            counting.is_simulated |= evidence.is_simulated
            self._save(counting)

    def manual(self) -> Incident:
        """The driver asks for help. A countdown already running is returned as it is."""
        with self._lock:
            return self._counting() or self._open_incident("manual", "critical", None)

    def cancel(self, incident_id: str) -> None:
        """Stop a countdown or a queued send. Repeating it is harmless."""
        with self._lock:
            incident = self._open.get(incident_id)
            if incident is None:
                stored = self._incidents.get(incident_id)
                if stored is None:
                    raise KeyError(incident_id)
                if stored.state != "cancelled":
                    raise TooLate(stored.state)
                return
            if incident.state == "dispatching":
                raise TooLate(incident.state)
            incident.state = "cancelled"
            del self._open[incident_id]
            self._incidents.update(incident_id, state="cancelled", cancelled_at=utc_ms())
            self._save_payload(incident)
        self._arbiter.clear("sos")
        self._arbiter.notify(
            Alert("info", "crash", "SOS cancelled", incident.is_simulated), alerts.CRASH, "chime"
        )

    def view(self) -> dict[str, Any] | None:
        """The newest incident of this run, for the live stream."""
        with self._lock:
            incident = self._latest
            if incident is None:
                return None
            remaining = None
            if incident.state == "countdown":
                remaining = max(0, round(incident.deadline - self._clock()))
            return {
                "id": incident.id,
                "state": incident.state,
                "severity": incident.severity,
                "trigger": incident.trigger,
                "seconds_remaining": remaining,
                "position": incident.position,
                "services": incident.services.as_dict(),
                "is_simulated": incident.is_simulated,
                # False means nobody will be, or was, contacted.
                "contacts_someone": self._uses_real_channel(incident),
            }

    def _uses_real_channel(self, incident: Incident) -> bool:
        return (
            self._real is not None and not incident.is_simulated and not self._settings.simulation
        )

    # --- incidents -------------------------------------------------------------

    def _counting(self) -> Incident | None:
        return next((i for i in self._open.values() if i.state == "countdown"), None)

    def _open_incident(self, trigger: str, severity: str, evidence: Evidence | None) -> Incident:
        now = self._clock()
        vehicle = self._vehicle.state()
        position = self._position
        simulated = self._settings.simulation or vehicle.is_simulated
        if evidence is not None:
            simulated |= evidence.is_simulated
        located = None
        if position is not None:
            simulated |= position.is_simulated
            located = {
                "lat": position.lat,
                "lon": position.lon,
                "accuracy_m": position.accuracy_m,
                "age_s": round(max(0.0, now - position.at), 1),
            }
        countdown = self._settings.crash.countdown_s
        message = "Crash detected" if trigger == "crash" else "SOS requested"
        details = {
            "message": message,
            "trigger": trigger,
            "evidence": None if evidence is None else asdict(evidence),
        }
        record = self._events.add(
            type="crash",
            severity=severity,
            is_simulated=simulated,
            trip_id=self._trip_id,
            lat=located and located["lat"],
            lon=located and located["lon"],
            details=details,
        )
        incident = Incident(
            id=str(uuid.uuid4()),
            event_id=record.id,
            trigger=trigger,
            severity=severity,
            state="countdown",
            created_at=utc_ms(),
            countdown_ends_at=utc_ms() + round(countdown * 1000),
            deadline=now + countdown,
            position=located,
            evidence=details["evidence"],
            is_simulated=simulated,
        )
        if located is None:
            incident.services = ServiceResult("no_position")
        self._incidents.create(
            id=incident.id,
            event_id=record.id,
            state=incident.state,
            severity=severity,
            countdown_ends_at=incident.countdown_ends_at,
            services_json=json.dumps(incident.services.as_dict()),
            is_simulated=simulated,
            created_at=incident.created_at,
        )
        self._open[incident.id] = self._latest = incident

        text = f"{message}: SOS in {countdown:.0f} s unless cancelled"
        alert = Alert("critical", "crash", text, simulated)
        self._arbiter.set(
            "sos", Condition(alert, alerts.CRASH, "crash_countdown", 1.0, vibrate=1.0)
        )
        self._bus.publish(EVENT_TOPIC, record)
        if located is not None:
            # On its own thread: the lookup must never delay the countdown or the send.
            threading.Thread(
                target=self._look_up,
                args=(incident, located["lat"], located["lon"]),
                name="services",
                daemon=True,
            ).start()
        return incident

    def _look_up(self, incident: Incident, lat: float, lon: float) -> None:
        try:
            result = self._finder.find(lat, lon)
        except Exception as error:
            log.exception("Nearby-services lookup failed")
            result = ServiceResult("unavailable", error=str(error))
        try:
            with self._lock:
                incident.services = result
                self._save(incident)
        except Exception:
            log.exception("Could not store nearby services")  # e.g. while shutting down

    def _dispatch(self, incident: Incident) -> None:
        channel: Dispatcher = self._real if self._uses_real_channel(incident) else self.mock
        payload = self._payload(incident)
        incident.attempts += 1
        error = None
        try:
            channel.send(payload)
        except Exception as failure:
            error = str(failure) or type(failure).__name__
            log.warning("SOS %s could not be sent: %s", incident.id, error)
        with self._lock:
            if error is None:
                incident.state = "sent"
                self._open.pop(incident.id, None)
            else:
                incident.state = "queued"
                wait = min(RETRY_S[0] * 2 ** (incident.attempts - 1), RETRY_S[1])
                incident.next_try = self._clock() + wait
            incident.dispatch_id = self._incidents.record_dispatch(
                incident.id,
                incident.dispatch_id,
                channel=channel.name,
                status=incident.state,
                attempts=incident.attempts,
                last_error=error,
            )
            self._save(incident)
        if self._counting() is None:
            self._arbiter.clear("sos")
        if incident.attempts == 1:
            if error:
                text = "SOS could not be sent; retrying"
            elif channel.real:
                text = "SOS sent"
            else:
                text = "SOS simulated: nothing was sent to anyone"
            self._arbiter.notify(
                Alert("critical", "crash", text, incident.is_simulated), alerts.CRASH, "chime"
            )

    def _payload(self, incident: Incident) -> dict[str, Any]:
        """Holds no personal or medical details: none are stored."""
        return {
            "incident_id": incident.id,
            "time_utc_ms": incident.created_at,
            "vehicle_id": self._settings.vehicle.id,
            "trigger": incident.trigger,
            "severity": incident.severity,
            "position": incident.position,
            "evidence": incident.evidence,
            "nearby_services": incident.services.as_dict(),
            "is_simulated": incident.is_simulated,
        }

    def _save(self, incident: Incident) -> None:
        self._incidents.update(
            incident.id,
            state=incident.state,
            severity=incident.severity,
            services_json=json.dumps(incident.services.as_dict()),
            is_simulated=incident.is_simulated,
        )
        self._save_payload(incident)

    def _save_payload(self, incident: Incident) -> None:
        message = "Crash detected" if incident.trigger == "crash" else "SOS requested"
        self._events.update(
            incident.event_id,
            severity=incident.severity,
            is_simulated=incident.is_simulated,
            details={
                "message": message,
                "trigger": incident.trigger,
                "evidence": incident.evidence,
                "sos_state": incident.state,
                "contacts_someone": self._uses_real_channel(incident),
                "payload": self._payload(incident),
            },
        )

    def _record_event(self, severity: str, simulated: bool, details: dict[str, Any]) -> None:
        vehicle: VehicleState = self._vehicle.state()
        self._events.add(
            type="crash",
            severity=severity,
            is_simulated=simulated or vehicle.is_simulated,
            trip_id=self._trip_id,
            lat=vehicle.lat,
            lon=vehicle.lon,
            details=details,
        )
