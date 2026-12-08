import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.hal.manager import SensorManager
from app.storage.models import Event
from app.vision.pipeline import VisionResult

EventType = Literal["collision", "drowsiness", "hazard", "crash", "sensor", "system"]
Severity = Literal["info", "caution", "warning", "critical"]


class HealthOut(BaseModel):
    status: Literal["ok", "degraded"]
    version: str


class ComponentOut(BaseModel):
    state: Literal["ok", "degraded", "offline", "not_implemented"]
    detail: str


class SystemStatusOut(BaseModel):
    version: str
    profile: str
    simulation: bool
    vehicle_id: str
    trip_id: str
    uptime_s: float
    peak_memory_mb: float
    database_revision: str | None
    components: dict[str, ComponentOut]


class EventOut(BaseModel):
    id: str
    trip_id: str | None
    type: EventType
    severity: Severity
    occurred_at: int
    lat: float | None
    lon: float | None
    is_simulated: bool
    details: dict[str, Any] | None

    @classmethod
    def from_record(cls, record: Event) -> "EventOut":
        fields = {name: getattr(record, name) for name in cls.model_fields if name != "details"}
        details = None if record.details_json is None else json.loads(record.details_json)
        return cls(**fields, details=details)


class EventPage(BaseModel):
    items: list[EventOut]
    next_cursor: str | None


class SensorOut(BaseModel):
    name: str
    mode: Literal["real", "simulated", "replay"]
    driver: str
    state: Literal["ok", "degraded", "offline"]
    rate_hz: float
    measured_hz: float
    last_sample_age_ms: int | None
    restarts: int
    error: str | None


class OutputOut(BaseModel):
    name: str
    mode: Literal["real", "simulated", "replay"]
    driver: str


class SensorListOut(BaseModel):
    sensors: list[SensorOut]
    outputs: list[OutputOut]


def sensor_list(manager: SensorManager, outputs: dict[str, Any]) -> SensorListOut:
    return SensorListOut(
        sensors=[
            SensorOut(
                name=status.info.id,
                mode=status.info.mode,
                driver=status.info.driver,
                state=status.state,
                rate_hz=status.rate_hz,
                measured_hz=status.measured_hz,
                last_sample_age_ms=status.last_sample_age_ms,
                restarts=status.restarts,
                error=status.error,
            )
            for status in manager.statuses()
        ],
        outputs=[
            OutputOut(name=name, mode=output.mode, driver=output.driver)
            for name, output in outputs.items()
        ],
    )


class ScenarioIn(BaseModel):
    name: Literal["cruise", "hard_brake", "pothole", "drowsy", "crash"]


class ScenarioOut(BaseModel):
    active: str
    elapsed_s: float
    available: list[str]


class TrackOut(BaseModel):
    id: int
    class_id: int
    name: str
    conf: float
    box: tuple[float, float, float, float]


class DetectionsOut(BaseModel):
    frame_id: int
    width: int
    height: int
    mode: Literal["real", "simulated", "replay"]
    inference_ms: float
    tracks: list[TrackOut]


def detections_message(result: VisionResult) -> DetectionsOut:
    return DetectionsOut(
        frame_id=result.frame.frame_id,
        width=result.frame.width,
        height=result.frame.height,
        mode=result.mode,
        inference_ms=result.inference_ms,
        tracks=[
            TrackOut(
                id=track.id,
                class_id=track.class_id,
                name=track.name,
                conf=round(track.conf, 3),
                box=tuple(round(value, 1) for value in track.xyxy),
            )
            for track in result.tracks
        ],
    )


class VisionOut(BaseModel):
    state: Literal["loading", "ok", "degraded", "offline"]
    detail: str
    backend: str | None
    provider: str | None
    fps: float
    inference_ms: float | None
    conf: float
    imgsz: int
    resize: str
    roi: tuple[float, float, float, float]
    detections: DetectionsOut | None


class HazardIn(BaseModel):
    type: Literal["pothole", "speed_breaker", "road_defect", "road_impact", "fog"]
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class HazardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    type: str
    lat: float
    lon: float
    confidence: float | None
    source: str
    sightings: int
    first_seen: int
    last_seen: int
    is_simulated: bool


class DispatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    channel: str
    status: str
    attempts: int
    last_error: str | None
    updated_at: int


class SosOut(BaseModel):
    id: str
    event_id: str | None
    state: str
    severity: str
    created_at: int
    countdown_ends_at: int | None
    cancelled_at: int | None
    is_simulated: bool
    services: dict[str, Any] | None
    dispatches: list[DispatchOut]


class ClipOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    event_id: str
    camera: str
    pre_s: float | None
    post_s: float | None
    bytes: int | None
    sha256: str | None
    locked: bool
    created_at: int


class TelemetryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    recorded_at: int
    lat: float | None
    lon: float | None
    speed_kmh: float | None
    accel_g: float | None
    fps: float | None
    min_ttc_s: float | None
    is_simulated: bool
