"""SOS incidents, blackbox clips and telemetry."""

import json

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from app.api.schemas import ClipOut, DispatchOut, SosOut, TelemetryOut
from app.safety.sos import TooLate

router = APIRouter()


def _incident(request: Request, incident_id: str) -> SosOut:
    state = request.app.state
    record = state.incidents.get(incident_id)
    if record is None:
        raise HTTPException(404, "SOS incident not found")
    return _out(request, record)


def _out(request: Request, record) -> SosOut:
    dispatches = request.app.state.incidents.dispatches(record.id)
    return SosOut(
        id=record.id,
        event_id=record.event_id,
        state=record.state,
        severity=record.severity,
        created_at=record.created_at,
        countdown_ends_at=record.countdown_ends_at,
        cancelled_at=record.cancelled_at,
        is_simulated=record.is_simulated,
        services=json.loads(record.services_json) if record.services_json else None,
        dispatches=[DispatchOut.model_validate(item) for item in dispatches],
    )


@router.get("/sos", response_model=list[SosOut], tags=["sos"])
def list_incidents(request: Request, limit: int = Query(default=20, ge=1, le=100)):
    return [_out(request, record) for record in request.app.state.incidents.recent(limit)]


@router.post("/sos/manual", response_model=SosOut, status_code=201, tags=["sos"])
def manual(request: Request) -> SosOut:
    return _incident(request, request.app.state.sos.manual().id)


@router.get("/sos/{incident_id}", response_model=SosOut, tags=["sos"])
def get_incident(request: Request, incident_id: str) -> SosOut:
    return _incident(request, incident_id)


@router.post("/sos/{incident_id}/cancel", response_model=SosOut, tags=["sos"])
def cancel(request: Request, incident_id: str) -> SosOut:
    try:
        request.app.state.sos.cancel(incident_id)
    except KeyError:
        raise HTTPException(404, "SOS incident not found") from None
    except TooLate:
        raise HTTPException(409, "Too late to cancel this SOS") from None
    return _incident(request, incident_id)


@router.get("/clips", response_model=list[ClipOut], tags=["blackbox"])
def list_clips(
    request: Request,
    event_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
):
    return request.app.state.clips.find(event_id, limit)


@router.get("/clips/{clip_id}", response_class=FileResponse, tags=["blackbox"])
def get_clip(request: Request, clip_id: str) -> FileResponse:
    state = request.app.state
    record = state.clips.get(clip_id)
    if record is None:
        raise HTTPException(404, "Clip not found")
    root = state.settings.storage.data_dir.resolve()
    path = (root / record.path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, "Clip file is missing")
    return FileResponse(path, media_type="video/mp4", filename=f"{record.camera}-{clip_id}.mp4")


@router.get("/telemetry", response_model=list[TelemetryOut], tags=["blackbox"])
def telemetry(
    request: Request,
    since: int | None = Query(default=None, ge=0, description="UTC milliseconds"),
    until: int | None = Query(default=None, ge=0, description="UTC milliseconds"),
    limit: int = Query(default=600, ge=1, le=3600),
):
    return request.app.state.telemetry.between(since, until, limit)
