# Intelligent Drive AI: Code Documentation

Key source files from `backend/app/` and `dashboard/src/` at commit `bc2aa48`.
Each listing is the complete file. The platform is advisory only: it does not control the vehicle.

See also: [SRS and Lab Report](SRS_Lab_Report.md).

## Contents

- [1. Main server](#1-main-server)
- [2. HAL manager](#2-hal-manager)
- [3. YOLOv11 detector](#3-yolov11-detector)
- [4. Collision and time-to-collision engine](#4-collision-and-time-to-collision-engine)
- [5. Driver monitoring system (DMS)](#5-driver-monitoring-system-dms)
- [6. Crash detection and blackbox](#6-crash-detection-and-blackbox)
- [7. Dashboard: main app](#7-dashboard-main-app)
- [8. Dashboard: live stream hook](#8-dashboard-live-stream-hook)
- [9. Dashboard: controls](#9-dashboard-controls)

## 1. Main server

### `backend/app/main.py`

Application factory that builds the FastAPI app and starts and stops every service in order.  
**Inputs:** layered settings, plus optional stand-ins for the detector loader and map lookup (used by tests).  
**Outputs:** a configured app with REST routes, the live WebSocket, the access guard and,  
when built, the dashboard files.

```python
"""Application factory and lifecycle."""

import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.adas.service import AdasService
from app.api.errors import register_error_handlers
from app.api.rest import adas, events, safety, sensors, system
from app.api.security import AccessGuard
from app.api.ws import live
from app.blackbox.recorder import Recorder
from app.blackbox.telemetry import TelemetryLogger
from app.core.config import Settings, load_settings
from app.core.event_bus import EventBus
from app.core.logging import configure_logging, remove_logging
from app.fusion.vehicle_state import VehicleStateEstimator
from app.hal.manager import SensorManager
from app.hal.notices import watch_sensor_state
from app.hal.registry import build_outputs, sensor_factories
from app.hal.simulated.world import ScenarioPlayer
from app.safety.alerts import AlertArbiter
from app.safety.services import Fetch, ServiceFinder
from app.safety.sos import EVENT_TOPIC, SosService
from app.storage.database import Database
from app.storage.repositories import (
    ClipRepository,
    EventRepository,
    HazardRepository,
    SosRepository,
    TelemetryRepository,
    TripRepository,
)
from app.vision.detectors import Detector
from app.vision.factory import build_detector
from app.vision.notices import watch_vision_state
from app.vision.pipeline import VisionPipeline

log = logging.getLogger(__name__)


DASHBOARD_HEADERS = {
    "content-security-policy": (
        "default-src 'self'; img-src 'self' data: blob: https://tile.openstreetmap.org; "
        "media-src blob:; style-src 'self' 'unsafe-inline'; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'"
    ),
    "x-content-type-options": "nosniff",
}


class DashboardFiles(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(DASHBOARD_HEADERS)
        return response


def create_app(
    settings: Settings | None = None,
    load_detector: Callable[[], Detector] | None = None,
    fetch_services: Fetch | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    # Built here so that a wrong driver name stops start-up before anything is opened.
    bus = EventBus()
    player = ScenarioPlayer()
    factories = sensor_factories(settings, player)
    outputs = build_outputs(settings, bus)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        handlers = configure_logging(settings.logging.level, settings.storage.data_dir / "logs")
        database = Database(settings.database_path)
        try:
            database.migrate()
            log.info("Database revision %s", database.revision())
            trips = TripRepository(database)
            trip = trips.start(settings.vehicle.id, settings.profile)

            app.state.settings = settings
            app.state.database = database
            app.state.events = EventRepository(database)
            app.state.bus = bus
            app.state.player = player
            app.state.outputs = outputs
            app.state.live_clients = set()
            app.state.trip_id = trip.id
            app.state.started_monotonic = time.monotonic()
            app.state.vehicle = VehicleStateEstimator(bus)
            app.state.sensors = SensorManager(
                factories, {name: s.rate_hz for name, s in settings.sensors.items()}, bus
            )

            def forward_alert(alert: dict) -> None:
                for client in list(app.state.live_clients):
                    client.push_alert(alert)

            unsubscribe = bus.subscribe("alert", forward_alert)
            arbiter = AlertArbiter(outputs)
            app.state.hazards = HazardRepository(database)
            watch_sensor_state(bus, app.state.events, arbiter, trip.id)
            road = settings.sensors.get("road_camera")
            app.state.vision = VisionPipeline(
                load_detector or (lambda: build_detector(settings.vision)),
                lambda: app.state.sensors.latest("road_camera"),
                bus,
                conf=settings.vision.conf,
                roi=settings.camera.roi,
                max_box_width=settings.camera.max_box_width,
            )
            watch_vision_state(
                bus,
                app.state.events,
                arbiter,
                trip.id,
                road is None or not road.driver.startswith("opencv.webcam"),
            )
            app.state.adas = AdasService(
                settings,
                bus,
                app.state.sensors,
                app.state.vision,
                app.state.vehicle,
                arbiter,
                app.state.events,
                app.state.hazards,
                player,
                trip.id,
            )
            app.state.clips = ClipRepository(database)
            app.state.incidents = SosRepository(database)
            app.state.telemetry = TelemetryRepository(database)
            app.state.recorder = Recorder(
                settings.blackbox,
                settings.storage.data_dir,
                app.state.sensors.latest,
                app.state.clips,
            )
            unsubscribe_recorder = bus.subscribe(EVENT_TOPIC, app.state.recorder.on_event)
            app.state.sos = SosService(
                settings,
                bus,
                app.state.vehicle,
                arbiter,
                app.state.events,
                app.state.incidents,
                ServiceFinder(
                    settings.services,
                    settings.storage.data_dir / "cache" / "services.json",
                    fetch_services,
                ),
                trip.id,
            )
            telemetry = TelemetryLogger(
                app.state.telemetry,
                app.state.vehicle,
                app.state.vision,
                app.state.adas,
                trip.id,
                settings.blackbox.telemetry_days,
            )
            try:
                for output in outputs.values():
                    output.start()
                app.state.recorder.start()
                app.state.sos.start()
                app.state.sensors.start()
                telemetry.start()
                app.state.vision.start()
                app.state.adas.start()
                log.info("Started profile=%s simulation=%s", settings.profile, settings.simulation)
                yield
            finally:
                telemetry.stop()
                app.state.sos.stop()
                app.state.adas.stop()
                app.state.recorder.stop()  # saves any clip still being recorded
                app.state.vision.stop()
                app.state.sensors.stop()
                for output in outputs.values():
                    output.stop()
                unsubscribe()
                unsubscribe_recorder()
                trips.end(trip.id)
                log.info("Stopped")
        finally:
            database.close()
            remove_logging(handlers)

    app = FastAPI(title="INTELLIGENT DRIVE AI", version=__version__, lifespan=lifespan)
    token = settings.server.api_token
    app.add_middleware(AccessGuard, token=token.get_secret_value() if token else None)
    register_error_handlers(app)
    app.include_router(system.router, prefix="/api/v1")
    app.include_router(events.router, prefix="/api/v1")
    app.include_router(sensors.router, prefix="/api/v1")
    app.include_router(adas.router, prefix="/api/v1")
    app.include_router(safety.router, prefix="/api/v1")
    app.include_router(live.router)
    # Mounted last so that it never hides an API route. Absent until `make dashboard`.
    dashboard = settings.server.dashboard_dir
    if (dashboard / "index.html").is_file():
        app.mount("/", DashboardFiles(directory=dashboard, html=True), name="dashboard")
    return app
```

## 2. HAL manager

### `backend/app/hal/manager.py`

Runs one polling thread per sensor and a supervisor that restarts failed or stalled drivers.  
**Inputs:** a driver factory and target rate for each sensor, and the event bus.  
**Outputs:** `sample.<name>` and `sensor.state` messages, the latest sample, and health status  
(`ok`, `degraded`, `offline`) with the measured rate.

```python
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
```

## 3. YOLOv11 detector

### `backend/app/vision/detectors.py`

Verifies the custom YOLOv11 model and runs it through ONNX Runtime or Ultralytics.  
**Inputs:** a BGR image and a minimum confidence; model, class and manifest files at load time.  
**Outputs:** a list of detections (class, confidence, box in original-image pixels).  
A missing or altered model raises `ModelError`; no other model is substituted.

```python
"""The custom YOLOv11 model, through ONNX Runtime or Ultralytics.

There is no fallback model: if the files cannot be verified, loading fails.

Frames are resized the way the training images were prepared. This dataset was
stretched to a square, so "stretch" is the default.
"""

import ast
import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, Protocol

import cv2
import numpy as np
import yaml

from app.vision.types import Detection

Resize = Literal["stretch", "letterbox"]
PAD_VALUE = 114


class ModelError(RuntimeError):
    pass


class Detector(Protocol):
    backend: str
    provider: str
    names: tuple[str, ...]

    def detect(self, image: np.ndarray, min_conf: float) -> list[Detection]: ...


def load_class_names(data_yaml: Path) -> tuple[str, ...]:
    if not data_yaml.is_file():
        raise ModelError(f"Missing class file {data_yaml.name}")
    names = (yaml.safe_load(data_yaml.read_text(encoding="utf-8")) or {}).get("names")
    if isinstance(names, dict):
        names = [names[key] for key in sorted(names)]
    if not names:
        raise ModelError(f"{data_yaml.name} lists no class names")
    return tuple(str(name) for name in names)


def verify_checksum(model: Path) -> None:
    """Compare with manifest.json written at export, so a swapped file is noticed."""
    if not model.is_file():
        raise ModelError(f"Missing model file {model.name}")
    manifest = model.parent / "manifest.json"
    if not manifest.is_file():
        raise ModelError("Missing manifest.json; run: make export-model")
    expected = json.loads(manifest.read_text(encoding="utf-8"))["sha256"].get(model.name)
    if expected != hashlib.sha256(model.read_bytes()).hexdigest():
        raise ModelError(f"{model.name} does not match manifest.json; run: make export-model")


def _check_names(found: dict[int, str], expected: tuple[str, ...]) -> None:
    if tuple(found[key] for key in sorted(found)) != expected:
        raise ModelError(f"Model classes {found} do not match data.yaml {list(expected)}")


def prepare(image: np.ndarray, size: int, resize: Resize):
    """Return the square input and the (scale_x, scale_y, pad_x, pad_y) used."""
    height, width = image.shape[:2]
    if resize == "stretch":
        square = cv2.resize(image, (size, size), interpolation=cv2.INTER_LINEAR)
        return square, (size / width, size / height, 0, 0)
    scale = min(size / width, size / height)
    new_width, new_height = round(width * scale), round(height * scale)
    pad_x, pad_y = (size - new_width) // 2, (size - new_height) // 2
    square = np.full((size, size, 3), PAD_VALUE, np.uint8)
    square[pad_y : pad_y + new_height, pad_x : pad_x + new_width] = cv2.resize(
        image, (new_width, new_height), interpolation=cv2.INTER_LINEAR
    )
    return square, (new_width / width, new_height / height, pad_x, pad_y)


def to_detections(
    rows: Sequence[Sequence[float]],
    transform: tuple[float, float, float, float],
    frame_shape: tuple[int, ...],
    names: tuple[str, ...],
    min_conf: float,
) -> list[Detection]:
    """Rows are x1, y1, x2, y2, confidence, class in model-input pixels."""
    scale_x, scale_y, pad_x, pad_y = transform
    height, width = frame_shape[:2]
    detections = []
    for x1, y1, x2, y2, conf, class_id in rows:
        index = int(class_id)
        if conf < min_conf or not 0 <= index < len(names):
            continue
        box = (
            float(np.clip((x1 - pad_x) / scale_x, 0, width)),
            float(np.clip((y1 - pad_y) / scale_y, 0, height)),
            float(np.clip((x2 - pad_x) / scale_x, 0, width)),
            float(np.clip((y2 - pad_y) / scale_y, 0, height)),
        )
        if box[2] > box[0] and box[3] > box[1]:
            detections.append(Detection(index, names[index], float(conf), box))
    return detections


class OnnxDetector:
    """best.onnx with non-maximum suppression inside the graph."""

    backend = "onnx"

    def __init__(
        self,
        model: Path,
        data_yaml: Path,
        *,
        imgsz: int = 512,
        resize: Resize = "stretch",
        provider: str = "cpu",
        threads: int = 4,
    ) -> None:
        import onnxruntime as ort

        self.names = load_class_names(data_yaml)
        verify_checksum(model)
        # CoreML is not offered: with NMS in the graph it fails on frames with no detections.
        wanted = {"cpu": "CPUExecutionProvider", "cuda": "CUDAExecutionProvider"}
        if wanted[provider] not in ort.get_available_providers():
            raise ModelError(f"ONNX Runtime has no '{provider}' provider on this machine")
        providers = list(dict.fromkeys([wanted[provider], "CPUExecutionProvider"]))
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        # Idle threads sleep instead of spinning, leaving the CPU to other modules.
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._session = ort.InferenceSession(str(model), options, providers=providers)
        self.provider = self._session.get_providers()[0].removesuffix("ExecutionProvider")
        metadata = self._session.get_modelmeta().custom_metadata_map
        _check_names(ast.literal_eval(metadata["names"]), self.names)
        shape = self._session.get_inputs()[0].shape
        if shape != [1, 3, imgsz, imgsz]:
            raise ModelError(f"Model input is {shape}, but imgsz is {imgsz}")
        if self._session.get_outputs()[0].shape[-1] != 6:
            raise ModelError("Expected an export with nms=True")
        self._input = self._session.get_inputs()[0].name
        self._size = imgsz
        self._resize = resize

    def detect(self, image: np.ndarray, min_conf: float) -> list[Detection]:
        square, transform = prepare(image, self._size, self._resize)
        tensor = square[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        rows = self._session.run(None, {self._input: np.ascontiguousarray(tensor)})[0][0]
        return to_detections(rows, transform, image.shape, self.names, min_conf)


class UltralyticsDetector:
    """best.pt, or a TensorRT engine built from it. Needs the model environment."""

    def __init__(
        self,
        model: Path,
        data_yaml: Path,
        *,
        imgsz: int = 512,
        resize: Resize = "stretch",
        backend: str = "pt",
    ) -> None:
        self.names = load_class_names(data_yaml)
        verify_checksum(model)  # before loading: a .pt file can execute code
        try:
            from ultralytics import YOLO
        except ImportError as error:
            raise ModelError("Ultralytics is not installed; use: make run-pt") from error
        self._model = YOLO(str(model), task="detect")
        _check_names(self._model.names, self.names)
        self.backend = backend
        self.provider = "Ultralytics"
        self._size = imgsz
        self._resize = resize

    def detect(self, image: np.ndarray, min_conf: float) -> list[Detection]:
        square, transform = prepare(image, self._size, self._resize)
        result = self._model.predict(
            square, imgsz=self._size, conf=min_conf, iou=0.45, max_det=100, verbose=False
        )[0]
        rows = result.boxes.data.cpu().numpy()
        return to_detections(rows, transform, image.shape, self.names, min_conf)
```

### `backend/app/vision/pipeline.py`

Runs the detector and tracker on the newest road frame in its own thread, skipping stale frames.  
**Inputs:** the latest road camera sample, confidence threshold, road-area crop and box-width filter.  
**Outputs:** tracked objects with inference time, published on `detections`, and a status report  
(state, frame rate, backend).

```python
"""Runs the detector on the newest road frame in its own thread.

Frames that arrive while a detection is running are skipped, never queued.
"""

import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

from app.core.clock import monotonic
from app.core.event_bus import EventBus
from app.hal.types import CameraFrame, Mode, Sample
from app.vision.detectors import Detector
from app.vision.tracker import Tracker
from app.vision.types import Track

log = logging.getLogger(__name__)

DETECTIONS_TOPIC = "detections"
VISION_STATE_TOPIC = "vision.state"
FRAME_STALE_S = 1.0
RESULT_STALE_S = 2.0
MAX_CONSECUTIVE_ERRORS = 5
LOW_CONF = 0.25  # the floor built into the ONNX export

State = Literal["loading", "ok", "degraded", "offline"]


@dataclass(frozen=True)
class VisionResult:
    frame: CameraFrame
    mode: Mode
    t_monotonic: float  # when the frame was captured
    tracks: tuple[Track, ...]
    inference_ms: float


@dataclass(frozen=True)
class VisionStatus:
    state: State
    detail: str
    backend: str | None
    provider: str | None
    fps: float
    inference_ms: float | None


class VisionPipeline:
    def __init__(
        self,
        load_detector: Callable[[], Detector],
        latest_frame: Callable[[], Sample | None],
        bus: EventBus,
        *,
        conf: float,
        roi: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
        max_box_width: float = 1.0,
    ) -> None:
        self._load = load_detector
        self._latest_frame = latest_frame
        self._bus = bus
        self._conf = conf
        self._roi = roi
        self._max_box_width = max_box_width
        self._tracker = Tracker(conf)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="vision", daemon=True)
        self._detector: Detector | None = None
        self._result: VisionResult | None = None
        self._finished: deque[float] = deque(maxlen=30)
        self._error: str | None = None
        self._errors = 0

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(5.0)

    def _run(self) -> None:
        try:
            detector = self._load()
        except Exception as error:
            log.error("Vision is offline: %s", error)
            with self._lock:
                self._error = str(error)
            self._bus.publish(VISION_STATE_TOPIC, str(error))
            return
        with self._lock:
            self._detector = detector
        log.info("Vision ready: %s on %s", detector.backend, detector.provider)

        last_id = None
        while not self._stop.is_set():
            sample = self._latest_frame()
            if (
                sample is None
                or sample.payload.frame_id == last_id
                or monotonic() - sample.t_monotonic > FRAME_STALE_S
            ):
                self._stop.wait(0.005)
                continue
            last_id = sample.payload.frame_id
            self.process(detector, sample)

    def process(self, detector: Detector, sample: Sample) -> None:
        started = monotonic()
        try:
            detections = self._detect(detector, sample.payload.image)
            tracks = self._tracker.update(detections, sample.t_monotonic)
        except Exception as error:
            log.exception("Detection failed")
            with self._lock:
                self._errors += 1
                self._error = str(error)
                failed = self._errors == MAX_CONSECUTIVE_ERRORS
            if failed:
                self._bus.publish(VISION_STATE_TOPIC, str(error))
            self._stop.wait(0.1)
            return
        finished = monotonic()
        result = VisionResult(
            sample.payload,
            sample.mode,
            sample.t_monotonic,
            tuple(tracks),
            round((finished - started) * 1000, 1),
        )
        with self._lock:
            self._result = result
            self._finished.append(finished)
            self._errors = 0
            self._error = None
        self._bus.publish(DETECTIONS_TOPIC, result)

    def _detect(self, detector: Detector, image) -> list:
        """Search the road area only, and report boxes in whole-frame pixels."""
        height, width = image.shape[:2]
        left, top, right, bottom = self._roi
        x0, y0 = round(left * width), round(top * height)
        x1, y1 = round(right * width), round(bottom * height)
        found = detector.detect(image[y0:y1, x0:x1], min(LOW_CONF, self._conf))
        if self._max_box_width < 1.0:
            widest = self._max_box_width * (x1 - x0)
            found = [d for d in found if d.xyxy[2] - d.xyxy[0] <= widest]
        if not (x0 or y0):
            return found
        return [
            replace(d, xyxy=(d.xyxy[0] + x0, d.xyxy[1] + y0, d.xyxy[2] + x0, d.xyxy[3] + y0))
            for d in found
        ]

    def latest(self) -> VisionResult | None:
        """The newest result, or None if it is too old to act on."""
        with self._lock:
            result, errors = self._result, self._errors
        if result is None or errors or monotonic() - result.t_monotonic > RESULT_STALE_S:
            return None
        return result

    def status(self) -> VisionStatus:
        fresh = self.latest()
        with self._lock:
            detector, error, errors = self._detector, self._error, self._errors
            finished = list(self._finished)
        if detector is None:
            state: State = "offline" if error else "loading"
            detail = error or "Loading model"
        elif errors >= MAX_CONSECUTIVE_ERRORS:
            state, detail = "offline", error or "Detection keeps failing"
        elif fresh is None:
            state, detail = "degraded", error or "No recent camera frame"
        else:
            state, detail = "ok", f"{fresh.mode} road camera"
        span = finished[-1] - finished[0] if len(finished) > 1 else 0.0
        return VisionStatus(
            state=state,
            detail=detail,
            backend=detector.backend if detector else None,
            provider=detector.provider if detector else None,
            fps=round((len(finished) - 1) / span, 1) if span > 0 and fresh else 0.0,
            inference_ms=fresh.inference_ms if fresh else None,
        )
```

## 4. Collision and time-to-collision engine

### `backend/app/adas/distance.py`

Estimates distance from one camera with the pinhole model and typical object heights.  
**Inputs:** a bounding box, the object's assumed height, frame size and camera settings.  
**Outputs:** distance, sideways offset, bearing and a low-confidence flag.  
These are estimates whose accuracy has not been measured.

```python
"""Distance from a single camera, using the pinhole model and typical object heights.

These are estimates. Error grows with range and with how far an object's real height
differs from the typical one, and is unknown until checked against measured distances.
"""

import math
from dataclasses import dataclass

from app.core.config import CameraSettings

EDGE_PX = 2.0
DISAGREEMENT = 0.4


@dataclass(frozen=True)
class DistanceEstimate:
    distance_m: float
    lateral_m: float  # positive to the right of the camera axis
    azimuth_deg: float
    low_confidence: bool


def focal_length_px(frame_width: int, horizontal_fov_deg: float) -> float:
    return (frame_width / 2) / math.tan(math.radians(horizontal_fov_deg) / 2)


def estimate_distance(
    box: tuple[float, float, float, float],
    object_height_m: float,
    frame_size: tuple[int, int],
    camera: CameraSettings,
) -> DistanceEstimate:
    width, height = frame_size
    x1, y1, x2, y2 = box
    focal = focal_length_px(width, camera.horizontal_fov_deg)
    distance = focal * object_height_m / max(y2 - y1, 1.0)
    offset = (x1 + x2) / 2 - width / 2

    # A box cut by the top or bottom of the searched area is shorter than the object,
    # so Z reads too far.
    top, bottom = camera.roi[1] * height, camera.roi[3] * height
    truncated = y1 <= top + EDGE_PX or y2 >= bottom - EDGE_PX
    # Cross-check with where the object meets a flat road.
    below_horizon = y2 - camera.horizon_ratio * height
    disagrees = False
    if below_horizon > 1.0:
        ground = focal * camera.height_m / below_horizon
        disagrees = abs(ground - distance) / distance > DISAGREEMENT
    return DistanceEstimate(
        distance_m=distance,
        lateral_m=offset * distance / focal,
        azimuth_deg=math.degrees(math.atan2(offset, focal)),
        low_confidence=truncated or disagrees,
    )
```

### `backend/app/adas/collision.py`

Fuses camera tracks with radar targets, filters distance and decides the warning stage.  
**Inputs:** tracks, radar targets, vehicle speed and whether any ranging source is available.  
**Outputs:** stage (`unavailable`, `none`, `caution`, `warning`, `critical`), assessed objects,  
the main threat, headway and a tailgating flag.

```python
"""Time to collision and staged warnings. Advisory only: nothing here controls the vehicle.

Camera tracks are given a distance from geometry. A radar target at the same bearing
replaces that distance. Radar targets without a camera match are assessed too.
"""

import itertools
import math
from dataclasses import dataclass, field
from typing import Literal

from app.adas.distance import estimate_distance
from app.core.config import CameraSettings, CollisionSettings
from app.hal.types import RadarTarget
from app.vision.types import Track

Stage = Literal["unavailable", "none", "caution", "warning", "critical"]
STAGES: tuple[Stage, ...] = ("none", "caution", "warning", "critical")

AZIMUTH_GATE_DEG = 5.0
RANGE_GATE = (0.5, 2.0)  # radar range relative to the camera estimate
MIN_SAMPLES = 5  # before a closing speed is trusted
MIN_CLOSING_MPS = 0.5
FORGET_AFTER_S = 1.0
ESCALATE_FRAMES = 3
RELEASE_FRAMES = 8
HYSTERESIS_S = 0.5
MOVING_KMH = 5.0
TAILGATE_HEADWAY_S = 1.0
TAILGATE_MIN_KMH = 20.0


class RangeFilter:
    """Constant-velocity Kalman filter on distance. Velocity is positive when opening."""

    def __init__(self, distance: float, at: float, noise_m: float) -> None:
        self.distance, self.velocity, self.at = distance, 0.0, at
        self.samples = 1
        self._p = [noise_m**2, 0.0, 0.0, 100.0]  # covariance, row by row

    def update(self, measured: float, at: float, noise_m: float, accel_noise: float = 3.0):
        dt = at - self.at
        if dt <= 0:
            return
        p00, p01, p10, p11 = self._p
        q = accel_noise**2
        p00 += dt * (p01 + p10) + dt * dt * p11 + q * dt**4 / 4
        p01 += dt * p11 + q * dt**3 / 2
        p10 += dt * p11 + q * dt**3 / 2
        p11 += q * dt * dt
        predicted = self.distance + self.velocity * dt
        residual = measured - predicted
        s = p00 + noise_m**2
        k0, k1 = p00 / s, p10 / s
        self.distance = predicted + k0 * residual
        self.velocity += k1 * residual
        self._p = [(1 - k0) * p00, (1 - k0) * p01, p10 - k1 * p00, p11 - k1 * p01]
        self.at = at
        self.samples += 1

    @property
    def ttc_s(self) -> float | None:
        if self.samples < MIN_SAMPLES or -self.velocity < MIN_CLOSING_MPS:
            return None
        return max(self.distance, 0.0) / -self.velocity


@dataclass(frozen=True)
class Measurement:
    key: str
    name: str
    distance_m: float
    lateral_m: float
    at: float
    source: Literal["camera", "radar", "camera+radar"]
    low_confidence: bool
    track_id: int | None = None


@dataclass(frozen=True)
class Assessment:
    key: str
    track_id: int | None
    name: str
    distance_m: float
    closing_mps: float | None
    ttc_s: float | None
    in_path: bool
    source: str
    low_confidence: bool


@dataclass(frozen=True)
class CollisionState:
    stage: Stage
    objects: tuple[Assessment, ...] = ()
    threat: Assessment | None = None
    headway_s: float | None = None
    tailgating: bool = False
    calibrated: bool = False
    is_simulated: bool = False


def camera_measurements(
    tracks: tuple[Track, ...],
    frame_size: tuple[int, int],
    at: float,
    camera: CameraSettings,
    heights: dict[str, float],
    radar: tuple[RadarTarget, ...] = (),
) -> tuple[list[Measurement], list[RadarTarget]]:
    """Return measurements for the tracks and the radar targets left unmatched."""
    free = list(radar)
    measurements = []
    for track in tracks:
        if track.name not in heights:
            continue
        estimate = estimate_distance(track.xyxy, heights[track.name], frame_size, camera)
        low, high = (estimate.distance_m * factor for factor in RANGE_GATE)
        matches = [
            target
            for target in free
            if abs(target.azimuth_deg - estimate.azimuth_deg) <= AZIMUTH_GATE_DEG
            and low <= target.range_m <= high
        ]
        distance, lateral, source = estimate.distance_m, estimate.lateral_m, "camera"
        low_confidence = estimate.low_confidence
        if matches:
            target = min(matches, key=lambda t: abs(t.range_m - estimate.distance_m))
            free.remove(target)
            distance, source, low_confidence = target.range_m, "camera+radar", False
            lateral = distance * math.sin(math.radians(estimate.azimuth_deg))
        measurements.append(
            Measurement(
                f"c{track.id}",
                track.name,
                distance,
                lateral,
                at,
                source,
                low_confidence,
                track.id,
            )
        )
    return measurements, free


@dataclass
class _Radar:
    key: str
    range_m: float
    azimuth_deg: float
    at: float


@dataclass
class CollisionAssessor:
    config: CollisionSettings
    _filters: dict[str, RangeFilter] = field(default_factory=dict)
    _latest: dict[str, Measurement] = field(default_factory=dict)
    _radar: list[_Radar] = field(default_factory=list)
    _stage: int = 0
    _pending: int = 0
    _count: int = 0
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    def radar_measurements(
        self, targets: list[RadarTarget] | tuple[RadarTarget, ...], at: float
    ) -> list[Measurement]:
        """Give unmatched radar targets a stable key from scan to scan."""
        self._radar = [r for r in self._radar if at - r.at <= FORGET_AFTER_S]
        free = list(self._radar)
        measurements = []
        for target in targets:
            near = [
                r
                for r in free
                if abs(r.azimuth_deg - target.azimuth_deg) <= AZIMUTH_GATE_DEG
                and abs(r.range_m - target.range_m) <= 3.0
            ]
            if near:
                known = min(near, key=lambda r: abs(r.range_m - target.range_m))
                free.remove(known)
            else:
                known = _Radar(f"r{next(self._ids)}", 0, 0, at)
                self._radar.append(known)
            known.range_m, known.azimuth_deg, known.at = target.range_m, target.azimuth_deg, at
            measurements.append(
                Measurement(
                    known.key,
                    "UNKNOWN",
                    target.range_m,
                    target.range_m * math.sin(math.radians(target.azimuth_deg)),
                    at,
                    "radar",
                    False,
                )
            )
        return measurements

    def update(
        self,
        measurements: list[Measurement],
        now: float,
        *,
        speed_kmh: float | None,
        available: bool,
        is_simulated: bool,
        calibrated: bool = False,
    ) -> CollisionState:
        for item in measurements:
            # Radar range is far steadier than a distance from box height.
            noise = 0.3 if "radar" in item.source else max(0.5, 0.08 * item.distance_m)
            tracked = self._filters.get(item.key)
            if tracked is None:
                self._filters[item.key] = RangeFilter(item.distance_m, item.at, noise)
            else:
                tracked.update(item.distance_m, item.at, noise)
            self._latest[item.key] = item
        for key in [k for k, m in self._latest.items() if now - m.at > FORGET_AFTER_S]:
            del self._latest[key], self._filters[key]

        if not available:
            self._stage = self._count = self._pending = 0
            return CollisionState("unavailable", calibrated=calibrated, is_simulated=is_simulated)

        objects = tuple(self._assess(key, item) for key, item in sorted(self._latest.items()))
        in_path = [o for o in objects if o.in_path]
        closing = [o for o in in_path if o.ttc_s is not None]
        threat = min(closing, key=lambda o: o.ttc_s, default=None)
        wanted = self._stage_for(threat.ttc_s if threat else None)
        if speed_kmh is not None and speed_kmh < MOVING_KMH:
            wanted = min(wanted, 1)  # standing still: do not sound alarms
        self._advance(wanted)

        headway = None
        if in_path and speed_kmh is not None and speed_kmh >= TAILGATE_MIN_KMH:
            headway = min(o.distance_m for o in in_path) / (speed_kmh / 3.6)
        tailgating = headway is not None and headway < TAILGATE_HEADWAY_S
        stage = max(self._stage, 1 if tailgating else 0)
        return CollisionState(
            STAGES[stage],
            objects,
            threat,
            None if headway is None else round(headway, 2),
            tailgating,
            calibrated,
            is_simulated,
        )

    def _assess(self, key: str, item: Measurement) -> Assessment:
        tracked = self._filters[key]
        closing = -tracked.velocity if tracked.samples >= MIN_SAMPLES else None
        ttc = tracked.ttc_s
        return Assessment(
            key=key,
            track_id=item.track_id,
            name=item.name,
            distance_m=round(tracked.distance, 1),
            closing_mps=None if closing is None else round(closing, 1),
            ttc_s=None if ttc is None else round(ttc, 2),
            in_path=abs(item.lateral_m) <= self.config.corridor_half_width_m,
            source=item.source,
            low_confidence=item.low_confidence,
        )

    def _stage_for(self, ttc: float | None) -> int:
        if ttc is None:
            return 0
        limits = (self.config.ttc_caution_s, self.config.ttc_warning_s, self.config.ttc_critical_s)
        stage = 0
        for level, limit in enumerate(limits, start=1):
            # Leaving a stage needs a margin above its limit.
            if ttc <= limit + (HYSTERESIS_S if self._stage >= level else 0.0):
                stage = level
        return stage

    def _advance(self, wanted: int) -> None:
        """Require several frames in a row before the stage changes."""
        if wanted == self._stage:
            self._count = 0
            return
        rising = wanted > self._stage
        if (wanted > self._stage) != (self._pending > self._stage):
            self._count = 0
        self._pending = wanted
        self._count += 1
        if self._count >= (ESCALATE_FRAMES if rising else RELEASE_FRAMES):
            self._stage, self._count = wanted, 0
```

## 5. Driver monitoring system (DMS)

### `backend/app/adas/dms/analyzers.py`

Turns driver camera frames into face measurements, using MediaPipe or the simulator.  
**Inputs:** a camera sample (MediaPipe) or the current scenario state (simulated).  
**Outputs:** eye aspect ratio, mouth aspect ratio and head pitch, or nothing when MediaPipe  
finds no face.

```python
"""Where face measurements come from: MediaPipe for camera images, or the simulator."""

import math
from pathlib import Path
from typing import Protocol

import numpy as np

from app.adas.dms.monitor import FaceObservation
from app.hal.simulated.world import ScenarioPlayer
from app.hal.types import Sample
from app.vision.detectors import verify_checksum

# Face-mesh landmark numbers: two corners, then pairs of upper and lower lid points.
RIGHT_EYE = (33, 133, (160, 144), (158, 153))
LEFT_EYE = (362, 263, (385, 380), (387, 373))
MOUTH = (78, 308, (13, 14))


class FaceAnalyzer(Protocol):
    source: str

    def analyze(self, sample: Sample) -> FaceObservation | None: ...

    def close(self) -> None: ...


def aspect_ratio(points: np.ndarray, shape: tuple) -> float:
    """Mean vertical opening divided by the corner-to-corner width."""
    first, second, *pairs = shape
    width = np.linalg.norm(points[first] - points[second])
    if width == 0:
        return 0.0
    opening = np.mean([np.linalg.norm(points[a] - points[b]) for a, b in pairs])
    return float(opening / width)


def pitch_from_matrix(matrix: np.ndarray) -> float:
    """Head pitch in degrees from MediaPipe's face transform; positive is nose down."""
    return math.degrees(math.atan2(matrix[2][1], matrix[2][2]))


class MediaPipeAnalyzer:
    source = "mediapipe"

    def __init__(self, model: Path) -> None:
        verify_checksum(model)
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision

        self._mp = mp
        self._landmarker = vision.FaceLandmarker.create_from_options(
            vision.FaceLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(model)),
                running_mode=vision.RunningMode.VIDEO,
                num_faces=1,
                output_facial_transformation_matrixes=True,
            )
        )
        self._last_ms = 0

    def analyze(self, sample: Sample) -> FaceObservation | None:
        frame = sample.payload
        rgb = np.ascontiguousarray(frame.image[:, :, ::-1])
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        self._last_ms = max(self._last_ms + 1, int(sample.t_monotonic * 1000))
        result = self._landmarker.detect_for_video(image, self._last_ms)
        if not result.face_landmarks:
            return None
        size = (frame.width, frame.height)
        points = np.array([(p.x, p.y) for p in result.face_landmarks[0]]) * size
        matrices = result.facial_transformation_matrixes
        return FaceObservation(
            ear=(aspect_ratio(points, RIGHT_EYE) + aspect_ratio(points, LEFT_EYE)) / 2,
            mar=aspect_ratio(points, MOUTH),
            pitch_deg=pitch_from_matrix(matrices[0]) if matrices else 0.0,
        )

    def close(self) -> None:
        self._landmarker.close()


class SimulatedAnalyzer:
    """The drawn face has no landmarks, so values come from the scenario itself."""

    source = "simulated"

    def __init__(self, player: ScenarioPlayer) -> None:
        self._player = player

    def analyze(self, sample: Sample) -> FaceObservation:
        state = self._player.snapshot().state
        return FaceObservation(
            ear=0.04 + 0.26 * state.eyes_open,
            mar=0.08 + 0.7 * state.yawn,
            pitch_deg=state.head_pitch_deg,
        )

    def close(self) -> None:
        pass
```

### `backend/app/adas/dms/monitor.py`

Calibrates to the driver and converts face measurements into a state and warning level.  
**Inputs:** one face observation (or none) and its timestamp.  
**Outputs:** `alert`, `drowsy` or `unknown`, a level from 0 to 4, the reason, and measures  
such as PERCLOS and yawn count.

```python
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
```

## 6. Crash detection and blackbox

### `backend/app/safety/crash.py`

Decides whether an impact was a crash, using pure logic with no threads or devices.  
**Inputs:** acceleration without gravity, vehicle speed and audio peaks, each with a timestamp.  
**Outputs:** a verdict (`confirmed`, `upgraded` or `dismissed`) with severity and evidence,  
or nothing when there is no change.

```python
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
```

### `backend/app/blackbox/recorder.py`

Buffers both cameras in memory and saves video from before and after serious events.  
**Inputs:** the latest camera samples and recorded events (crash, critical collision or drowsiness).  
**Outputs:** MP4 clips under `data/clips/` and clip records with SHA-256; the oldest unlocked  
clips are deleted above the size cap.

```python
"""Keeps the last seconds of both cameras in memory and saves them around an event.

Frames are held as JPEG. A clip is written on its own thread, so recording carries on.
Time with no camera frame is shown black rather than as a frozen picture, and anything
from a simulated or recorded source is labelled in the picture itself.
Clips stay on this device. The driver camera clip shows the driver's face.
"""

import hashlib
import logging
import queue
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from app.core.clock import monotonic
from app.core.config import BlackboxSettings
from app.hal.types import Sample
from app.storage.models import Event
from app.storage.repositories import ClipRepository

log = logging.getLogger(__name__)

CAMERAS = {"road_camera": "road", "driver_camera": "driver"}
MAX_WIDTH = 640
JPEG_QUALITY = 75
GAP_S = 1.0  # longer without a frame is a gap
MAX_PENDING = 4  # events being recorded at once
CODECS = ("avc1", "mp4v")  # H.264 plays in browsers; the other is a fallback


@dataclass(frozen=True)
class Stored:
    at: float
    jpeg: bytes


@dataclass
class Recording:
    event_id: str
    locked: bool
    triggered_at: float
    until: float
    frames: dict[str, list[Stored]] = field(default_factory=dict)


class Recorder:
    def __init__(
        self,
        config: BlackboxSettings,
        data_dir: Path,
        latest: Callable[[str], Sample | None],
        clips: ClipRepository,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._config = config
        self._data_dir = data_dir
        self._latest = latest
        self._clips = clips
        self._clock = clock
        self._lock = threading.Lock()
        self._ring: dict[str, deque[Stored]] = {name: deque() for name in CAMERAS}
        self._seen: dict[str, int] = {}
        self._pending: list[Recording] = []
        self._cooldown: dict[str, float] = {}
        self._jobs: queue.Queue[Recording | None] = queue.Queue()
        self._stop = threading.Event()
        self._capture_thread = threading.Thread(target=self._run, name="blackbox", daemon=True)
        self._writer_thread = threading.Thread(target=self._write_loop, name="clips", daemon=True)

    def start(self) -> None:
        self._capture_thread.start()
        self._writer_thread.start()

    def stop(self) -> None:
        """Save whatever is being recorded before shutting down."""
        self._stop.set()
        if self._capture_thread.is_alive():
            self._capture_thread.join(3.0)
        self.finish(now=float("inf"))
        if self._writer_thread.is_alive():
            self._jobs.put(None)
            self._writer_thread.join(30.0)

    def on_event(self, event: Event) -> None:
        """Crashes are always kept; critical warnings are kept until space is needed."""
        if event.type == "crash":
            self.trigger(event.id, locked=True)
        elif event.severity == "critical" and event.type in ("collision", "drowsiness"):
            now = self._clock()
            if now - self._cooldown.get(event.type, -1e9) >= self._config.cooldown_s:
                self._cooldown[event.type] = now
                self.trigger(event.id, locked=False)

    def trigger(self, event_id: str, *, locked: bool) -> bool:
        now = self._clock()
        with self._lock:
            if len(self._pending) >= MAX_PENDING:
                if not locked:
                    return False
                # A crash takes the place of the oldest unlocked recording, if any.
                spare = next((r for r in self._pending if not r.locked), None)
                if spare is not None:
                    self._pending.remove(spare)
            recording = Recording(event_id, locked, now, now + self._config.post_s)
            for camera, ring in self._ring.items():
                recording.frames[camera] = [f for f in ring if f.at >= now - self._config.pre_s]
            self._pending.append(recording)
        return True

    # --- capture ---------------------------------------------------------------

    def _run(self) -> None:
        period = 1.0 / self._config.fps
        due = monotonic()
        while not self._stop.is_set():
            try:
                now = self._clock()
                self.capture(now)
                self.finish(now)
            except Exception:
                log.exception("Blackbox capture failed")
                self._stop.wait(0.5)
            due = max(due + period, monotonic())
            self._stop.wait(due - monotonic())

    def capture(self, now: float) -> None:
        for camera, ring in self._ring.items():
            sample = self._latest(camera)
            if sample is None or sample.payload.frame_id == self._seen.get(camera):
                continue
            self._seen[camera] = sample.payload.frame_id
            jpeg = self._encode(sample)
            if jpeg is None:
                continue
            stored = Stored(sample.t_monotonic, jpeg)
            with self._lock:
                ring.append(stored)
                while ring and ring[0].at < now - self._config.pre_s:
                    ring.popleft()
                for recording in self._pending:
                    if recording.triggered_at < stored.at <= recording.until:
                        recording.frames[camera].append(stored)

    def _encode(self, sample: Sample) -> bytes | None:
        image = sample.payload.image
        height, width = image.shape[:2]
        if width > MAX_WIDTH:
            size = (MAX_WIDTH, round(height * MAX_WIDTH / width))
            image = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
        if sample.mode != "real":
            image = image.copy()
            label = "SIMULATED" if sample.mode == "simulated" else "RECORDING REPLAY"
            for colour, thickness in (((0, 0, 0), 3), ((0, 255, 255), 1)):
                cv2.putText(
                    image,
                    label,
                    (8, image.shape[0] - 10),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.5,
                    colour,
                    thickness,
                    cv2.LINE_AA,
                )
        ok, buffer = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        return buffer.tobytes() if ok else None

    def finish(self, now: float) -> None:
        with self._lock:
            done = [r for r in self._pending if now >= r.until]
            self._pending = [r for r in self._pending if now < r.until]
        for recording in done:
            self._jobs.put(recording)

    # --- writing ---------------------------------------------------------------

    def _write_loop(self) -> None:
        while (recording := self._jobs.get()) is not None:
            try:
                self.write(recording)
            except Exception:
                log.exception("Could not save the clip for event %s", recording.event_id)

    def write(self, recording: Recording) -> None:
        folder = self._data_dir / "clips" / recording.event_id
        for camera, frames in recording.frames.items():
            if not frames:
                continue
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{CAMERAS[camera]}.mp4"
            self._write_video(path, frames)
            self._clips.add(
                event_id=recording.event_id,
                camera=CAMERAS[camera],
                path=path.relative_to(self._data_dir).as_posix(),
                pre_s=round(max(0.0, recording.triggered_at - frames[0].at), 1),
                post_s=round(max(0.0, frames[-1].at - recording.triggered_at), 1),
                bytes=path.stat().st_size,
                sha256=_sha256(path),
                locked=recording.locked,
            )
        self.enforce_cap()

    def _write_video(self, path: Path, frames: list[Stored]) -> None:
        first = cv2.imdecode(np.frombuffer(frames[0].jpeg, np.uint8), cv2.IMREAD_COLOR)
        height, width = (value - value % 2 for value in first.shape[:2])  # H.264 needs even
        writer = None
        for codec in CODECS:
            writer = cv2.VideoWriter(
                str(path), cv2.VideoWriter_fourcc(*codec), self._config.fps, (width, height)
            )
            if writer.isOpened():
                break
            writer.release()
            writer = None
        if writer is None:
            raise RuntimeError("No video encoder is available")
        black = np.zeros((height, width, 3), np.uint8)
        try:
            # One output frame per tick of real time, so the clip plays at true speed.
            start, step = frames[0].at, 1.0 / self._config.fps
            index, image, decoded = 0, first, 0
            for tick in range(int((frames[-1].at - start) / step + 0.5) + 1):
                at = start + tick * step
                while index + 1 < len(frames) and frames[index + 1].at <= at + step / 2:
                    index += 1
                if index != decoded:
                    data = np.frombuffer(frames[index].jpeg, np.uint8)
                    image, decoded = cv2.imdecode(data, cv2.IMREAD_COLOR), index
                if at - frames[index].at > GAP_S:
                    writer.write(black)
                elif image.shape[:2] == (height, width):
                    writer.write(image)
                else:
                    writer.write(cv2.resize(image, (width, height)))
        finally:
            writer.release()

    def enforce_cap(self) -> None:
        """Delete the oldest unlocked clips until under the cap. Locked ones are kept."""
        cap = self._config.max_gb * 1024**3
        total = self._clips.total_bytes()
        for clip in self._clips.unlocked_oldest_first():
            if total <= cap:
                return
            path = self._data_dir / clip.path
            path.unlink(missing_ok=True)
            if path.parent.is_dir() and not any(path.parent.iterdir()):
                path.parent.rmdir()
            self._clips.delete(clip.id)
            total -= clip.bytes or 0
        if total > cap:
            log.warning("Locked clips alone exceed the blackbox limit; none were deleted")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
```

## 7. Dashboard: main app

### `dashboard/src/App.tsx`

Top-level React component: header, tabs, connection and simulation banners, SOS overlay.  
**Inputs:** live data from `useLive` and `/api/v1/system/status`.  
**Outputs:** the rendered Live, Map, History or Settings page.

```tsx
import { useEffect, useState } from 'react'
import { get } from './api'
import { History } from './components/History'
import { LivePage } from './components/LivePage'
import { MapView } from './components/MapView'
import { Settings } from './components/Settings'
import { SosOverlay } from './components/SosOverlay'
import { useLive } from './live'
import { notReal } from './lib'

const TABS = ['Live', 'Map', 'History', 'Settings'] as const
type Tab = (typeof TABS)[number]

export interface System {
  simulation: boolean
  profile: string
  vehicle_id: string
}

export function App() {
  const [tab, setTab] = useState<Tab>('Live')
  const [tokenVersion, setTokenVersion] = useState(0)
  const [system, setSystem] = useState<System | null>(null)
  const [problem, setProblem] = useState('')
  const live = useLive(tokenVersion)

  useEffect(() => {
    get<System>('/system/status')
      .then((status) => {
        setSystem(status)
        setProblem('')
      })
      .catch((error: Error) => setProblem(error.message))
  }, [tokenVersion, live.connected])

  const simulated = notReal(live.sensors?.sensors ?? [])
  const speed = live.vehicle?.speed_kmh

  return (
    <div className="mx-auto max-w-7xl p-3">
      <header className="mb-3 flex flex-wrap items-center gap-x-6 gap-y-2">
        <h1 className="text-lg font-bold">INTELLIGENT DRIVE AI</h1>
        <span className={live.connected ? 'text-emerald-400' : 'font-semibold text-red-400'}>
          ● {live.connected ? 'Connected' : 'No connection'}
        </span>
        <span>Speed {speed == null ? '--' : `${Math.round(speed)} km/h`}</span>
        <span className="text-slate-400">Advisory only</span>
        <nav className="ml-auto flex gap-1">
          {TABS.map((name) => (
            <button
              key={name}
              className={`button ${tab === name ? 'border-sky-500 text-sky-300' : ''}`}
              onClick={() => setTab(name)}
            >
              {name}
            </button>
          ))}
        </nav>
      </header>

      {!live.connected && (
        <p className="mb-3 rounded border border-red-700 bg-red-950 p-2 text-sm">
          Live values are hidden until the connection returns.
          {problem && ` ${problem}. If this server needs a token, enter it under Settings.`}
        </p>
      )}
      {simulated.length > 0 && (
        <p className="mb-3 rounded border border-amber-600 bg-amber-950 p-2 text-sm text-amber-200">
          <strong>SIMULATION.</strong> Not real: {simulated.join(', ')}. No sound is produced and no
          one is contacted.
        </p>
      )}

      {tab === 'Live' && <LivePage live={live} simulation={system?.simulation ?? false} />}
      {tab === 'Map' && <MapView live={live} />}
      {tab === 'History' && <History />}
      {tab === 'Settings' && (
        <Settings system={system} onTokenChange={() => setTokenVersion((v) => v + 1)} />
      )}

      <SosOverlay sos={live.sos} />
    </div>
  )
}
```

## 8. Dashboard: live stream hook

### `dashboard/src/live.ts`

React hook holding the single WebSocket connection to the backend, with reconnect and watchdog.  
**Inputs:** a token version number; the stored token is read when connecting.  
**Outputs:** a `Live` object with the latest state, alerts and camera pictures.  
All values are cleared when the connection closes or goes silent.

```typescript
import { useEffect, useRef, useState } from 'react'
import { getToken } from './api'
import { parseFrame, socketProtocols } from './lib'
import type {
  Alert,
  Collision,
  Detections,
  Driver,
  FrameHeader,
  Road,
  Sensors,
  Sos,
  Vehicle,
} from './types'

export interface Picture {
  header: FrameHeader
  bitmap: ImageBitmap
}

export interface Live {
  connected: boolean
  vehicle: Vehicle | null
  sensors: Sensors | null
  collision: Collision | null
  driver: Driver | null
  road: Road | null
  detections: Detections | null
  sos: Sos | null
  alerts: (Alert & { key: number; at: number })[]
  roadPicture: Picture | null
  driverPicture: Picture | null
}

const EMPTY: Live = {
  connected: false,
  vehicle: null,
  sensors: null,
  collision: null,
  driver: null,
  road: null,
  detections: null,
  sos: null,
  alerts: [],
  roadPicture: null,
  driverPicture: null,
}

const TOPICS = [
  'vehicle',
  'sensors',
  'alert',
  'sos',
  'frame',
  'detections',
  'collision',
  'dms',
  'road',
]
const SILENCE_MS = 3000 // the server sends several messages a second

/** One connection to the backend. When it drops, every value is cleared, never left stale. */
export function useLive(tokenVersion: number): Live {
  const [live, setLive] = useState<Live>(EMPTY)
  const alertKey = useRef(0)

  useEffect(() => {
    let socket: WebSocket | null = null
    let retry: number | undefined
    let closed = false
    let heard = 0
    const decoding = new Set<string>()

    const update = (change: (old: Live) => Live) => {
      if (!closed) setLive(change)
    }

    const picture = async (buffer: ArrayBuffer) => {
      const { header, jpeg } = parseFrame(buffer)
      // Skip a frame rather than queue it if the previous one is still being decoded.
      if (decoding.has(header.camera)) return
      decoding.add(header.camera)
      try {
        const blob = new Blob([jpeg as BlobPart], { type: 'image/jpeg' })
        const bitmap = await createImageBitmap(blob)
        const field = header.camera === 'road_camera' ? 'roadPicture' : 'driverPicture'
        update((old) => ({ ...old, [field]: { header, bitmap } }))
      } finally {
        decoding.delete(header.camera)
      }
    }

    const connect = () => {
      const scheme = location.protocol === 'https:' ? 'wss' : 'ws'
      socket = new WebSocket(`${scheme}://${location.host}/ws/v1/live`, socketProtocols(getToken()))
      socket.binaryType = 'arraybuffer'
      socket.onopen = () => {
        heard = Date.now()
        socket?.send(JSON.stringify({ type: 'subscribe', data: { topics: TOPICS } }))
        update((old) => ({ ...old, connected: true }))
      }
      socket.onmessage = (message) => {
        heard = Date.now()
        if (message.data instanceof ArrayBuffer) {
          picture(message.data).catch(() => undefined)
          return
        }
        const { type, data } = JSON.parse(message.data)
        if (type === 'alert') {
          const alert = { ...data, key: ++alertKey.current, at: Date.now() }
          update((old) => ({ ...old, alerts: [alert, ...old.alerts].slice(0, 6) }))
          return
        }
        const field = (
          {
            vehicle: 'vehicle',
            sensors: 'sensors',
            collision: 'collision',
            dms: 'driver',
            road: 'road',
            detections: 'detections',
            sos: 'sos',
          } as Record<string, keyof Live>
        )[type]
        if (field) update((old) => ({ ...old, [field]: data }))
      }
      socket.onclose = () => {
        update(() => EMPTY)
        if (!closed) retry = window.setTimeout(connect, 2000)
      }
    }

    // A link that has gone quiet is treated as lost, so old values do not look current.
    const watchdog = window.setInterval(() => {
      if (socket?.readyState === WebSocket.OPEN && Date.now() - heard > SILENCE_MS) {
        update(() => EMPTY)
        socket.close()
      }
    }, 1000)

    connect()
    return () => {
      closed = true
      window.clearTimeout(retry)
      window.clearInterval(watchdog)
      socket?.close()
      setLive(EMPTY)
    }
  }, [tokenVersion])

  return live
}
```

## 9. Dashboard: controls

### `dashboard/src/components/LivePage.tsx`

The Live tab: camera views, collision figures, warnings, driver state, sensors and controls.  
**Inputs:** the `Live` object and whether the profile is a simulation.  
**Outputs:** the rendered page; the SOS button (press twice) posts to `/sos/manual` and  
scenario buttons post to `/sim/scenario`.

```tsx
import { useEffect, useState } from 'react'
import { post } from '../api'
import type { Live } from '../live'
import { nearestInPath } from '../lib'
import { CameraView } from './CameraView'

const STAGE_COLOUR: Record<string, string> = {
  none: 'text-emerald-400',
  caution: 'text-yellow-300',
  warning: 'text-orange-400',
  critical: 'text-red-500',
}
const LEVEL_STYLE: Record<string, string> = {
  info: 'border-slate-600',
  caution: 'border-yellow-500',
  warning: 'border-orange-500',
  critical: 'border-red-500 bg-red-950',
}
const SCENARIOS = ['cruise', 'hard_brake', 'pothole', 'drowsy', 'crash']

function Metric({ label, value, colour }: { label: string; value: string; colour?: string }) {
  return (
    <div className="panel">
      <div className="title">{label}</div>
      <div className={`text-2xl font-semibold ${colour ?? ''}`}>{value}</div>
    </div>
  )
}

export function LivePage({ live, simulation }: { live: Live; simulation: boolean }) {
  const [note, setNote] = useState('')
  const [armed, setArmed] = useState(false)
  const { collision, driver, sensors } = live
  const nearest = nearestInPath(collision)
  const ttc = collision?.threat?.ttc_s

  useEffect(() => {
    if (!armed) return
    const timer = window.setTimeout(() => setArmed(false), 4000)
    return () => window.clearTimeout(timer)
  }, [armed])

  const act = (path: string, body?: unknown) =>
    post(path, body)
      .then(() => setNote(''))
      .catch((error: Error) => setNote(error.message))

  return (
    <div className="grid gap-3 lg:grid-cols-3">
      <div className="space-y-3 lg:col-span-2">
        <div className="panel">
          <div className="title">
            Road camera {live.roadPicture && `· ${live.roadPicture.header.mode}`}
            {live.detections && ` · ${live.detections.inference_ms.toFixed(0)} ms`}
            {live.road && ` · ${live.road.condition}`}
          </div>
          <CameraView
            picture={live.roadPicture}
            detections={live.detections}
            collision={collision}
          />
        </div>
        <div className="grid grid-cols-3 gap-3">
          <Metric
            label={`Nearest in lane${collision && !collision.calibrated ? ' (rough)' : ''}`}
            value={nearest === null ? '--' : `${nearest.toFixed(0)} m`}
          />
          <Metric label="Time to collision" value={ttc == null ? '--' : `${ttc.toFixed(1)} s`} />
          <Metric
            label="Risk"
            value={collision?.stage ?? '--'}
            colour={STAGE_COLOUR[collision?.stage ?? '']}
          />
        </div>
        <div className="panel">
          <div className="title">Warnings</div>
          {live.alerts.length === 0 && <p className="text-sm text-slate-500">None yet.</p>}
          <ul className="space-y-1">
            {live.alerts.map((alert) => (
              <li
                key={alert.key}
                className={`rounded border-l-4 px-2 py-1 text-sm ${LEVEL_STYLE[alert.level]}`}
              >
                {new Date(alert.at).toLocaleTimeString()} · {alert.message}
                {alert.is_simulated && <span className="text-slate-400"> (simulated)</span>}
              </li>
            ))}
          </ul>
        </div>
      </div>

      <div className="space-y-3">
        <div className="panel">
          <div className="title">
            Driver {live.driverPicture && `· ${live.driverPicture.header.mode}`}
          </div>
          <CameraView picture={live.driverPicture} />
          <p className={`mt-2 text-lg font-semibold ${driver && driver.level >= 2 ? 'text-red-400' : ''}`}>
            {driver ? `${driver.state.toUpperCase()} · level ${driver.level}` : '--'}
          </p>
          <p className="text-sm text-slate-400">{driver?.reason}</p>
          <p className="text-sm text-slate-400">
            Eyes {driver?.ear?.toFixed(2) ?? '--'} · Mouth {driver?.mar?.toFixed(2) ?? '--'} · Head{' '}
            {driver?.pitch_deg?.toFixed(0) ?? '--'}°
          </p>
        </div>

        <div className="panel">
          <div className="title">Sensors and outputs</div>
          <table className="w-full text-sm">
            <tbody>
              {sensors?.sensors.map((s) => (
                <tr key={s.name} title={s.error ?? ''}>
                  <td>{s.name.replace('_', ' ')}</td>
                  <td className={s.mode === 'real' ? 'text-emerald-400' : 'text-amber-300'}>
                    {s.mode.toUpperCase()}
                  </td>
                  <td className={s.state === 'ok' ? 'text-emerald-400' : 'text-red-400'}>
                    {s.state}
                  </td>
                  <td className="text-right text-slate-400">{s.measured_hz.toFixed(0)} Hz</td>
                </tr>
              ))}
              {sensors?.outputs.map((o) => (
                <tr key={o.name}>
                  <td>{o.name}</td>
                  <td className={o.mode === 'real' ? 'text-emerald-400' : 'text-amber-300'}>
                    {o.mode.toUpperCase()}
                  </td>
                  <td />
                  <td />
                </tr>
              ))}
            </tbody>
          </table>
          {!sensors && <p className="text-sm text-slate-500">--</p>}
        </div>

        <div className="panel space-y-2">
          <div className="title">Controls</div>
          <button
            className="button w-full border-red-700 bg-red-900 font-semibold hover:bg-red-800"
            disabled={!live.connected}
            onClick={() => {
              if (!armed) return setArmed(true)
              setArmed(false)
              void act('/sos/manual')
            }}
          >
            {armed ? 'Press again to start the SOS countdown' : 'SOS'}
          </button>
          {simulation && (
            <div className="flex flex-wrap gap-1">
              {SCENARIOS.map((name) => (
                <button
                  key={name}
                  className="button"
                  disabled={!live.connected}
                  onClick={() => void act('/sim/scenario', { name })}
                >
                  {name.replace('_', ' ')}
                </button>
              ))}
            </div>
          )}
          {note && <p className="text-sm text-red-400">{note}</p>}
        </div>
      </div>
    </div>
  )
}
```

### `dashboard/src/components/SosOverlay.tsx`

Panel shown during an SOS with the countdown, nearby services and the cancel button.  
**Inputs:** the current SOS message from the live stream.  
**Outputs:** the rendered panel; cancelling posts to `/sos/{id}/cancel`.  
It states clearly when nobody will be contacted.

```tsx
import { useEffect, useState } from 'react'
import { post } from '../api'
import type { Sos } from '../types'

function Services({ sos }: { sos: Sos }) {
  const { status, services } = sos.services
  if (!services.length) {
    return (
      <p className="text-sm text-slate-300">
        Nearby services: {status === 'pending' ? 'looking…' : status.replace('_', ' ')}
      </p>
    )
  }
  return (
    <ul className="max-h-48 space-y-1 overflow-auto text-sm">
      {services.map((s) => (
        <li key={`${s.kind}-${s.lat}-${s.lon}`}>
          <span className="uppercase">{s.kind}</span> · {s.name} · {(s.distance_m / 1000).toFixed(1)}{' '}
          km straight line · {s.lat.toFixed(5)}, {s.lon.toFixed(5)}
          {s.phone && ` · ${s.phone}`}
        </li>
      ))}
    </ul>
  )
}

export function SosOverlay({ sos }: { sos: Sos | null }) {
  const [dismissed, setDismissed] = useState('')
  const [error, setError] = useState('')
  const key = sos ? `${sos.id}:${sos.state}` : ''

  useEffect(() => setError(''), [sos?.id])

  if (!sos || (sos.state !== 'countdown' && dismissed === key)) return null
  const counting = sos.state === 'countdown'
  const heading = {
    countdown: `${sos.trigger === 'crash' ? 'Crash detected' : 'SOS requested'}: sending in ${sos.seconds_remaining} s`,
    cancelled: 'SOS cancelled',
    dispatching: 'Sending SOS…',
    queued: 'SOS not sent yet: retrying',
    sent: sos.contacts_someone ? 'SOS sent' : 'SOS not delivered: nobody was contacted',
  }[sos.state]

  const cancel = () =>
    post(`/sos/${encodeURIComponent(sos.id)}/cancel`).catch((e: Error) => setError(e.message))

  return (
    <div
      role="alertdialog"
      aria-label="SOS"
      className="fixed inset-x-0 bottom-0 z-[2000] border-t-4 border-red-500 bg-red-950/95 p-4"
    >
      <div className="mx-auto max-w-3xl space-y-3">
        <h2 className="text-xl font-bold">{heading ?? `SOS ${sos.state}`}</h2>
        {!sos.contacts_someone && sos.state !== 'cancelled' && (
          <p className="rounded bg-amber-300 px-2 py-1 font-semibold text-black">
            No real SOS channel is in use. Nobody will be contacted: call for help yourself.
          </p>
        )}
        <Services sos={sos} />
        <p className="text-xs text-slate-300">Hospitals and police listed here are not contacted.</p>
        {(counting || sos.state === 'queued') && (
          <button
            className="w-full cursor-pointer rounded bg-white py-4 text-xl font-bold text-red-900"
            onClick={() => void cancel()}
          >
            I'M OK: CANCEL
          </button>
        )}
        {!counting && (
          <button className="button" onClick={() => setDismissed(key)}>
            Close
          </button>
        )}
        {error && <p className="text-sm text-amber-300">{error}</p>}
      </div>
    </div>
  )
}
```
