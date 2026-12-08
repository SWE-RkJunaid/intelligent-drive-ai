from fastapi import APIRouter, HTTPException, Query, Request

from app.adas.service import AdasSnapshot
from app.api.schemas import HazardIn, HazardOut

router = APIRouter()


@router.get("/adas", response_model=AdasSnapshot, tags=["adas"])
def adas(request: Request) -> AdasSnapshot:
    return request.app.state.adas.snapshot()


@router.get("/hazards", response_model=list[HazardOut], tags=["hazards"])
def list_hazards(
    request: Request,
    min_lat: float = Query(default=-90, ge=-90, le=90),
    min_lon: float = Query(default=-180, ge=-180, le=180),
    max_lat: float = Query(default=90, ge=-90, le=90),
    max_lon: float = Query(default=180, ge=-180, le=180),
    limit: int = Query(default=200, ge=1, le=1000),
):
    if min_lat > max_lat or min_lon > max_lon:
        raise HTTPException(422, "Bounding box minimum exceeds maximum")
    return request.app.state.hazards.list((min_lat, min_lon, max_lat, max_lon), limit)


@router.post("/hazards", response_model=HazardOut, status_code=201, tags=["hazards"])
def report_hazard(request: Request, body: HazardIn):
    state = request.app.state
    return state.hazards.upsert(
        type=body.type,
        lat=body.lat,
        lon=body.lon,
        confidence=1.0,
        source="manual",
        is_simulated=state.settings.simulation,
        merge_radius_m=state.settings.hazards.merge_radius_m,
    )
