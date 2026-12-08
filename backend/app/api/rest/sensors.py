from fastapi import APIRouter, HTTPException, Request

from app.api.schemas import ScenarioIn, ScenarioOut, SensorListOut, sensor_list
from app.hal.simulated.world import SCENARIOS

router = APIRouter()


@router.get("/sensors", response_model=SensorListOut, tags=["sensors"])
def sensors(request: Request) -> SensorListOut:
    return sensor_list(request.app.state.sensors, request.app.state.outputs)


def _scenario(request: Request) -> ScenarioOut:
    snapshot = request.app.state.player.snapshot()
    return ScenarioOut(
        active=snapshot.scenario,
        elapsed_s=round(snapshot.elapsed_s, 2),
        available=sorted(SCENARIOS),
    )


def _require_simulation(request: Request) -> None:
    if not request.app.state.settings.simulation:
        raise HTTPException(403, "Scenarios are only available on simulation profiles")


@router.get("/sim/scenario", response_model=ScenarioOut, tags=["simulation"])
def current_scenario(request: Request) -> ScenarioOut:
    _require_simulation(request)
    return _scenario(request)


@router.post("/sim/scenario", response_model=ScenarioOut, tags=["simulation"])
def play_scenario(request: Request, body: ScenarioIn) -> ScenarioOut:
    """Only simulated sensors react to a scenario."""
    _require_simulation(request)
    request.app.state.player.play(body.name)
    return _scenario(request)
