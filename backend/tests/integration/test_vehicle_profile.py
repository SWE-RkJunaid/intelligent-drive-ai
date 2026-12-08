"""The Jetson profile must start with only cameras, and invent nothing."""

from fastapi.testclient import TestClient

from app.hal.hardware import webcam
from app.main import create_app
from tests.conftest import LOCAL, FakeDetector, wait_for


class NoCamera:
    def __init__(self, *_):
        pass

    def isOpened(self):
        return False

    def release(self):
        pass


def test_jetson_profile_starts_without_any_simulator(make_settings, monkeypatch):
    monkeypatch.setattr(webcam.cv2, "VideoCapture", NoCamera)  # never open a real camera
    settings = make_settings(IDAI_PROFILE="jetson-vehicle")
    assert not settings.simulation
    app = create_app(settings, load_detector=FakeDetector)
    with TestClient(app, **LOCAL) as client:
        body = client.get("/api/v1/sensors").json()
        assert {s["mode"] for s in body["sensors"]} == {"real"}
        assert body["outputs"] == []
        assert wait_for(
            lambda: all(
                s["state"] == "offline" for s in client.get("/api/v1/sensors").json()["sensors"]
            )
        )
        vehicle = app.state.vehicle.state()
        assert vehicle.speed_kmh is None and vehicle.lat is None
        assert client.get("/api/v1/sim/scenario").status_code in (403, 404, 409)
        incident = client.post("/api/v1/sos/manual").json()
        assert incident["services"]["status"] == "no_position"
        # Real data, but no real channel: the screen must not claim anyone was reached.
        view = app.state.sos.view()
        assert (view["is_simulated"], view["contacts_someone"]) == (False, False)
