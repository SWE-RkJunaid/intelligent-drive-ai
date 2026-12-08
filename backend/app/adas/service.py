"""Runs collision, driver and road analysis, raises alerts and records events."""

import logging
import threading
from collections import deque
from dataclasses import dataclass
from typing import Any

from app.adas.collision import STAGES, CollisionAssessor, CollisionState, camera_measurements
from app.adas.dms.analyzers import FaceAnalyzer, MediaPipeAnalyzer, SimulatedAnalyzer
from app.adas.dms.monitor import DriverMonitor, DriverStatus
from app.adas.hazards.impact import Impact, ImpactDetector
from app.adas.hazards.visibility import Visibility, VisibilityFilter, analyze_visibility
from app.core.clock import monotonic
from app.core.config import Settings
from app.core.event_bus import EventBus
from app.fusion.vehicle_state import VehicleState, VehicleStateEstimator
from app.hal.manager import SensorManager, sample_topic
from app.hal.simulated.world import ScenarioPlayer
from app.hal.types import Alert, Sample
from app.safety import alerts
from app.safety.alerts import AlertArbiter, Condition
from app.storage.repositories import EventRepository, HazardRepository
from app.vision.pipeline import VisionPipeline

log = logging.getLogger(__name__)

RADAR_MAX_AGE_S = 0.5
CAMERA_MAX_AGE_S = 1.0
HEARTBEAT_S = 0.2
VISIBILITY_EVERY_S = 1.0


@dataclass(frozen=True)
class RoadStatus:
    visibility: Visibility | None
    condition: str  # clear, night, fog or unknown, filtered over several frames
    is_simulated: bool
    experimental: bool = True


@dataclass(frozen=True)
class AdasSnapshot:
    collision: CollisionState
    driver: DriverStatus
    driver_source: str | None  # "mediapipe" or "simulated"
    road: RoadStatus


class AdasService:
    def __init__(
        self,
        settings: Settings,
        bus: EventBus,
        sensors: SensorManager,
        vision: VisionPipeline,
        vehicle: VehicleStateEstimator,
        arbiter: AlertArbiter,
        events: EventRepository,
        hazards: HazardRepository,
        player: ScenarioPlayer,
        trip_id: str,
    ) -> None:
        self._settings = settings
        self._bus = bus
        self._sensors = sensors
        self._vision = vision
        self._vehicle = vehicle
        self._arbiter = arbiter
        self._events = events
        self._hazards = hazards
        self._player = player
        self._trip_id = trip_id

        self._assessor = CollisionAssessor(settings.collision)
        self._monitor = DriverMonitor()
        self._impacts = ImpactDetector(settings.hazards.impact_g)
        self._visibility = VisibilityFilter()
        self._pending_impacts: deque[tuple[Impact, VehicleState, bool]] = deque(maxlen=20)

        self._lock = threading.Lock()
        self._collision = CollisionState("unavailable")
        self._driver = DriverStatus("unknown", 0, "Starting")
        self._driver_source: str | None = None
        self._road = RoadStatus(None, "clear", False)

        self._analyzers: dict[str, FaceAnalyzer] = {}
        self._dms_failed = False
        self._last_frame = self._last_scan = self._last_face = None
        self._assessed_at = self._looked_at = 0.0
        self._recorded_stage = 0
        self._drowsy_recorded = 0

        self._stop = threading.Event()
        self._threads = [
            threading.Thread(target=self._loop, args=(self.step_road,), name="adas", daemon=True),
            threading.Thread(target=self._loop, args=(self.step_driver,), name="dms", daemon=True),
        ]
        bus.subscribe(sample_topic("imu"), self._on_imu)

    def start(self) -> None:
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            if thread.is_alive():
                thread.join(3.0)
        for analyzer in self._analyzers.values():
            analyzer.close()

    def snapshot(self) -> AdasSnapshot:
        with self._lock:
            return AdasSnapshot(self._collision, self._driver, self._driver_source, self._road)

    def _loop(self, step) -> None:
        while not self._stop.wait(0.02):
            try:
                step(monotonic())
            except Exception:
                log.exception("Analysis step failed")
                self._stop.wait(0.5)

    # --- road -----------------------------------------------------------------

    def step_road(self, now: float) -> None:
        self._step_collision(now)
        self._step_impacts()
        if now - self._looked_at >= VISIBILITY_EVERY_S:
            self._looked_at = now
            self._step_visibility(now)
        self._arbiter.tick()

    def _usable_radar(self, now: float) -> Sample | None:
        radar = self._sensors.latest("radar")
        if radar is None or not radar.valid or now - radar.t_monotonic > RADAR_MAX_AGE_S:
            return None
        # Never mix a simulated radar into a real or recorded camera scene. Judge by the
        # configured camera, which is known before its first frame arrives.
        camera = self._sensors.workers.get("road_camera")
        if radar.mode != "real" and camera is not None and camera.info.mode != radar.mode:
            return None
        return radar

    def _step_collision(self, now: float) -> None:
        result = self._vision.latest()
        radar = self._usable_radar(now)
        new_frame = result is not None and result.frame.frame_id != self._last_frame
        new_scan = radar is not None and radar.t_monotonic != self._last_scan
        # With a working camera, assess once per frame; otherwise once per radar scan.
        fresh = new_frame if result is not None else new_scan
        if not fresh and now - self._assessed_at < HEARTBEAT_S:
            return
        self._assessed_at = now

        measurements = []
        if fresh:
            targets = radar.payload.targets if radar else ()
            if result is not None:
                self._last_frame = result.frame.frame_id
                measurements, targets = camera_measurements(
                    result.tracks,
                    (result.frame.width, result.frame.height),
                    result.t_monotonic,
                    self._settings.camera,
                    self._settings.collision.object_heights_m,
                    targets,
                )
            if radar:
                self._last_scan = radar.t_monotonic
                measurements += self._assessor.radar_measurements(targets, radar.t_monotonic)

        vehicle = self._vehicle.state()
        modes = [item.mode for item in (result, radar) if item is not None]
        state = self._assessor.update(
            measurements,
            now,
            speed_kmh=vehicle.speed_kmh,
            available=bool(modes),
            is_simulated=any(mode != "real" for mode in modes) or vehicle.is_simulated,
            calibrated=self._settings.camera.calibrated,
        )
        with self._lock:
            self._collision = state
        self._announce_collision(state)

    def _announce_collision(self, state: CollisionState) -> None:
        if state.stage in ("none", "unavailable"):
            self._arbiter.clear("collision")
            self._recorded_stage = 0
            return
        threat = state.threat
        if threat is None or state.stage == "caution" and state.tailgating:
            message = "Following too closely"
        else:
            name = "object ahead" if threat.name == "UNKNOWN" else threat.name
            message = f"Closing on {name}: {threat.ttc_s:.1f} s"
        priority, pattern, repeat = {
            "caution": (alerts.COLLISION_CAUTION, None, None),
            "warning": (alerts.COLLISION_WARNING, "collision_warning", 1.0),
            "critical": (alerts.COLLISION_CRITICAL, "collision_critical", 0.4),
        }[state.stage]
        alert = Alert(state.stage, "collision", message, state.is_simulated)
        self._arbiter.set("collision", Condition(alert, priority, pattern, repeat))

        level = STAGES.index(state.stage)
        if level < 2:
            self._recorded_stage = 0  # a later escalation is a new episode
        if level >= 2 and level > self._recorded_stage and threat is not None:
            self._recorded_stage = level
            self._record(
                "collision",
                state.stage,
                state.is_simulated,
                {
                    "message": message,
                    "object": threat.name,
                    "distance_m": threat.distance_m,
                    "ttc_s": threat.ttc_s,
                    "source": threat.source,
                    "calibrated": state.calibrated,
                },
            )

    # --- hazards --------------------------------------------------------------

    def _on_imu(self, sample: Sample) -> None:
        # Runs on the IMU thread: detect only, and leave database work to the road thread.
        vehicle = self._vehicle.state()
        impact = self._impacts.update(sample.payload, vehicle.speed_kmh, sample.t_monotonic)
        if impact:
            simulated = sample.mode != "real" or vehicle.is_simulated
            self._pending_impacts.append((impact, vehicle, simulated))

    def _step_impacts(self) -> None:
        while self._pending_impacts:
            impact, vehicle, simulated = self._pending_impacts.popleft()
            message = "Road impact: pothole or speed breaker"
            self._arbiter.notify(
                Alert("caution", "hazard", message, simulated), alerts.HAZARD, "hazard"
            )
            self._add_hazard("road_impact", vehicle, impact.confidence, "imu", simulated)
            self._record(
                "hazard",
                "caution",
                simulated,
                {"message": message, "peak_g": impact.peak_g},
                vehicle,
            )

    def _step_visibility(self, now: float) -> None:
        camera = self._sensors.latest("road_camera")
        if camera is None or now - camera.t_monotonic > CAMERA_MAX_AGE_S:
            self._arbiter.clear("visibility")
            with self._lock:
                self._road = RoadStatus(None, "unknown", False)
            return
        observed = analyze_visibility(camera.payload.image)
        changed = self._visibility.update(observed.condition)
        condition = self._visibility.condition
        simulated = camera.mode != "real"
        with self._lock:
            self._road = RoadStatus(observed, condition, simulated)
        if condition != "fog":
            self._arbiter.clear("visibility")
            return
        message = "Reduced visibility: possible fog"
        alert = Alert("caution", "hazard", message, simulated)
        self._arbiter.set("visibility", Condition(alert, alerts.HAZARD))
        if changed:
            vehicle = self._vehicle.state()
            self._add_hazard("fog", vehicle, 0.4, "camera", simulated or vehicle.is_simulated)
            self._record("hazard", "caution", simulated, {"message": message}, vehicle)

    def _add_hazard(
        self, kind: str, vehicle: VehicleState, confidence: float, source: str, simulated: bool
    ) -> None:
        if vehicle.lat is None or vehicle.lon is None:
            return  # without a position there is nothing to put on the map
        self._hazards.upsert(
            type=kind,
            lat=vehicle.lat,
            lon=vehicle.lon,
            confidence=confidence,
            source=source,
            is_simulated=simulated,
            merge_radius_m=self._settings.hazards.merge_radius_m,
        )

    # --- driver ---------------------------------------------------------------

    def step_driver(self, now: float) -> None:
        sample = self._sensors.latest("driver_camera")
        if sample is None or now - sample.t_monotonic > CAMERA_MAX_AGE_S:
            self._set_driver(DriverStatus("unknown", 0, "Driver camera unavailable"), None)
            self._arbiter.clear("drowsiness")
            return
        if sample.payload.frame_id == self._last_face:
            return
        self._last_face = sample.payload.frame_id
        analyzer = self._analyzer(sample.mode)
        if analyzer is None:
            self._set_driver(DriverStatus("unknown", 0, "Driver monitoring is offline"), None)
            return
        status = self._monitor.update(analyzer.analyze(sample), sample.t_monotonic)
        self._set_driver(status, analyzer.source)
        self._announce_driver(status, sample.mode != "real")

    def _analyzer(self, mode: str) -> FaceAnalyzer | None:
        kind = "simulated" if mode == "simulated" else "mediapipe"
        if kind not in self._analyzers:
            if kind == "simulated":
                self._analyzers[kind] = SimulatedAnalyzer(self._player)
            elif not self._dms_failed:
                try:
                    self._analyzers[kind] = MediaPipeAnalyzer(self._settings.dms.model)
                except Exception as error:
                    self._dms_failed = True
                    log.error("Driver monitoring is offline: %s", error)
                    message = "Driver monitoring is offline"
                    self._arbiter.notify(
                        Alert("warning", "system", message, mode != "real"),
                        alerts.SYSTEM,
                        "dms_offline",
                    )
                    self._record(
                        "system",
                        "warning",
                        mode != "real",
                        {"message": message, "error": str(error)},
                    )
        return self._analyzers.get(kind)

    def _set_driver(self, status: DriverStatus, source: str | None) -> None:
        with self._lock:
            self._driver, self._driver_source = status, source

    def _announce_driver(self, status: DriverStatus, simulated: bool) -> None:
        level = status.level
        if status.state == "unknown":
            speed = self._vehicle.state().speed_kmh
            if speed is None or speed < 5.0:
                level = 0  # nobody needs to be in the seat while parked
        if level == 0:
            self._arbiter.clear("drowsiness")
            self._drowsy_recorded = 0
            return
        severity = {1: "info", 2: "caution", 3: "warning", 4: "critical"}[level]
        priority, pattern, repeat, vibrate = {
            1: (alerts.DROWSY_NOTICE, None, None, None),
            2: (alerts.DROWSY_CHIME, "chime", None, None),
            3: (alerts.DROWSY_ALARM, "wake_up", 1.0, None),
            4: (alerts.DROWSY_CRITICAL, "wake_up_loud", 0.5, 1.0),
        }[level]
        alert = Alert(severity, "drowsiness", status.reason, simulated)
        self._arbiter.set("drowsiness", Condition(alert, priority, pattern, repeat, vibrate))
        if level >= 2 and level > self._drowsy_recorded:
            self._drowsy_recorded = level
            self._record(
                "drowsiness",
                severity,
                simulated,
                {"message": status.reason, "level": level, "perclos": status.perclos},
            )

    # --- common ---------------------------------------------------------------

    def _record(
        self,
        kind: str,
        severity: str,
        simulated: bool,
        details: dict[str, Any],
        vehicle: VehicleState | None = None,
    ) -> None:
        vehicle = vehicle or self._vehicle.state()
        try:
            record = self._events.add(
                type=kind,
                severity=severity,
                is_simulated=simulated,
                trip_id=self._trip_id,
                lat=vehicle.lat,
                lon=vehicle.lon,
                details=details,
            )
            self._bus.publish("event.recorded", record)
        except Exception:
            # Recording must never stop the warnings.
            log.exception("Could not record a %s event", kind)
