"""The whole path on simulators: crash scenario, countdown, lookup, mock send, clips."""

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import LOCAL, FakeDetector, wait_for

PLACES = {
    "elements": [
        {"lat": 23.752, "lon": 90.391, "tags": {"amenity": "hospital", "name": "Test Hospital"}},
        {"lat": 23.749, "lon": 90.389, "tags": {"amenity": "police", "name": "Test Police"}},
    ]
}


@pytest.fixture
def app(make_settings):
    settings = make_settings(IDAI_SERVICES="overpass")
    settings = settings.model_copy(
        update={
            "crash": settings.crash.model_copy(update={"countdown_s": 3.0}),
            "blackbox": settings.blackbox.model_copy(update={"pre_s": 2.0, "post_s": 1.0}),
        }
    )
    return create_app(settings, load_detector=FakeDetector, fetch_services=lambda *_: PLACES)


def incidents(client):
    return client.get("/api/v1/sos").json()


def crash(client):
    assert wait_for(lambda: client.app.state.vehicle.state().lat is not None)
    assert client.post("/api/v1/sim/scenario", json={"name": "crash"}).status_code == 200
    assert wait_for(lambda: incidents(client), timeout=6)
    return incidents(client)[0]


def test_crash_scenario_to_mock_send_with_clips(app):
    with TestClient(app, **LOCAL) as client:
        incident = crash(client)
        assert incident["state"] == "countdown" and incident["is_simulated"]
        assert wait_for(lambda: incidents(client)[0]["state"] == "sent", timeout=6)
        (sent,) = incidents(client)
        assert sent["dispatches"][0]["channel"] == "mock"
        assert {s["name"] for s in sent["services"]["services"]} == {
            "Test Hospital",
            "Test Police",
        }
        url = f"/api/v1/clips?event_id={sent['event_id']}"
        assert wait_for(lambda: len(client.get(url).json()) == 2, timeout=6)
        clip = client.get(url).json()[0]
        assert clip["locked"]
        video = client.get(f"/api/v1/clips/{clip['id']}")
        assert video.status_code == 200 and video.headers["content-type"] == "video/mp4"
        event = client.get(f"/api/v1/events/{sent['event_id']}").json()
        assert event["details"]["payload"]["position"]["lat"]
        assert len(client.app.state.sos.mock.sent) == 1
        assert wait_for(lambda: client.get("/api/v1/telemetry").json(), timeout=3)


def test_the_driver_can_cancel_over_the_live_stream(app):
    with TestClient(app, **LOCAL) as client:
        with client.websocket_connect("/ws/v1/live", headers={"host": "127.0.0.1"}) as socket:
            incident = crash(client)
            socket.send_json({"type": "sos_cancel", "data": {"id": incident["id"]}})
            for _ in range(500):
                message = socket.receive_json()
                if message["type"] == "sos" and message["data"]["state"] == "cancelled":
                    break
            else:
                pytest.fail("no cancellation was reported")
        assert client.post(f"/api/v1/sos/{incident['id']}/cancel").status_code == 200
        assert not client.app.state.sos.mock.sent


def test_manual_sos_and_errors(app):
    with TestClient(app, **LOCAL) as client:
        created = client.post("/api/v1/sos/manual")
        assert created.status_code == 201
        incident = created.json()["id"]
        assert wait_for(lambda: incidents(client)[0]["state"] == "sent", timeout=6)
        assert client.post(f"/api/v1/sos/{incident}/cancel").status_code == 409
        assert client.post("/api/v1/sos/none/cancel").status_code == 404
        assert client.get("/api/v1/clips/none").status_code == 404
        # A page from another site must not be able to raise an alarm.
        refused = client.post("/api/v1/sos/manual", headers={"origin": "https://example.com"})
        assert refused.status_code == 403
