import resource
import sys
import time
from dataclasses import asdict

from fastapi import APIRouter, Request

from app import __version__
from app.api.schemas import ComponentOut, HealthOut, SystemStatusOut, VisionOut, detections_message

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthOut)
def health(request: Request) -> HealthOut:
    state = "ok" if request.app.state.database.ping() else "degraded"
    return HealthOut(status=state, version=__version__)


@router.get("/system/status", response_model=SystemStatusOut)
def system_status(request: Request) -> SystemStatusOut:
    state = request.app.state
    settings = state.settings
    database_ok = state.database.ping()
    vision = state.vision.status()
    return SystemStatusOut(
        version=__version__,
        profile=settings.profile,
        simulation=settings.simulation,
        vehicle_id=settings.vehicle.id,
        trip_id=state.trip_id,
        uptime_s=round(time.monotonic() - state.started_monotonic, 1),
        peak_memory_mb=_peak_memory_mb(),
        database_revision=state.database.revision() if database_ok else None,
        components={
            "database": ComponentOut(state="ok" if database_ok else "offline", detail="SQLite"),
            "sensors": _sensor_component(state.sensors),
            "vision": ComponentOut(
                state="degraded" if vision.state == "loading" else vision.state,
                detail=vision.detail,
            ),
        },
    )


@router.get("/vision", response_model=VisionOut)
def vision_status(request: Request) -> VisionOut:
    state = request.app.state
    config = state.settings.vision
    result = state.vision.latest()
    return VisionOut(
        **asdict(state.vision.status()),
        conf=config.conf,
        imgsz=config.imgsz,
        resize=config.resize,
        roi=state.settings.camera.roi,
        detections=None if result is None else detections_message(result),
    )


def _sensor_component(manager) -> ComponentOut:
    statuses = manager.statuses()
    ok = sum(status.state == "ok" for status in statuses)
    simulated = sum(status.info.mode != "real" for status in statuses)
    if not statuses or all(status.state == "offline" for status in statuses):
        state = "offline"
    else:
        state = "ok" if ok == len(statuses) else "degraded"
    detail = f"{ok}/{len(statuses)} ok; {simulated} not real"
    return ComponentOut(state=state, detail=detail)


def _peak_memory_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    divisor = 1024 * 1024 if sys.platform == "darwin" else 1024  # bytes on macOS, KiB on Linux
    return round(peak / divisor, 1)
