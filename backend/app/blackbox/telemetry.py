"""Writes one line of vehicle data a second and drops old lines."""

import logging
import threading

from app.core.clock import utc_ms
from app.fusion.vehicle_state import VehicleStateEstimator
from app.storage.repositories import TelemetryRepository

log = logging.getLogger(__name__)

PERIOD_S = 1.0
PRUNE_EVERY = 3600  # lines written between clean-ups


class TelemetryLogger:
    def __init__(
        self,
        repository: TelemetryRepository,
        vehicle: VehicleStateEstimator,
        vision,
        adas,
        trip_id: str,
        keep_days: float,
    ) -> None:
        self._repository = repository
        self._vehicle = vehicle
        self._vision = vision
        self._adas = adas
        self._trip_id = trip_id
        self._keep_ms = int(keep_days * 86_400_000)
        self._written = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="telemetry", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(3.0)

    def _run(self) -> None:
        while not self._stop.wait(PERIOD_S):
            try:
                self.write()
            except Exception:
                log.exception("Could not record telemetry")

    def write(self) -> None:
        if self._written % PRUNE_EVERY == 0:
            self._repository.prune(utc_ms() - self._keep_ms)
        vehicle = self._vehicle.state()
        threat = self._adas.snapshot().collision.threat
        self._repository.add(
            trip_id=self._trip_id,
            recorded_at=utc_ms(),
            lat=vehicle.lat,
            lon=vehicle.lon,
            speed_kmh=vehicle.speed_kmh,
            accel_g=vehicle.peak_accel_g,
            fps=self._vision.status().fps,
            min_ttc_s=None if threat is None else threat.ttc_s,
            is_simulated=vehicle.is_simulated,
        )
        self._written += 1
