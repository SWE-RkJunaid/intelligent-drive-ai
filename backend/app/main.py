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
