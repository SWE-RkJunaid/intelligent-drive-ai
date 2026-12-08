"""Whole-application runs of the simulator scenarios. They take real time."""

import time

import cv2
import numpy as np
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import LOCAL, FakeDetector, wait_for


def play(client, name):
    assert client.post("/api/v1/sim/scenario", json={"name": name}).status_code == 200


def watch(client, seconds, read):
    seen, end = [], time.monotonic() + seconds
    while time.monotonic() < end:
        seen.append(read(client.get("/api/v1/adas").json()))
        time.sleep(0.05)
    return seen


def events(client, kind):
    return client.get("/api/v1/events", params={"type": kind}).json()["items"]


def ready(client):
    assert wait_for(
        lambda: client.get("/api/v1/adas").json()["collision"]["stage"] == "none", timeout=5
    )


def test_hard_brake_raises_a_collision_warning(client):
    ready(client)
    play(client, "hard_brake")
    stages = watch(client, 6.0, lambda body: body["collision"]["stage"])
    assert "warning" in stages or "critical" in stages
    recorded = events(client, "collision")
    assert recorded and all(e["is_simulated"] for e in recorded)
    assert recorded[0]["details"]["source"] == "radar"


def test_pothole_is_mapped(client):
    ready(client)
    assert wait_for(lambda: client.app.state.vehicle.state().lat is not None)
    play(client, "pothole")
    assert wait_for(lambda: client.get("/api/v1/hazards").json(), timeout=6)
    (hazard,) = client.get("/api/v1/hazards").json()
    assert (hazard["type"], hazard["is_simulated"]) == ("road_impact", True)
    assert not events(client, "collision")


def test_drowsy_driver_is_woken(client):
    ready(client)
    time.sleep(3.2)  # calibration on an alert driver
    play(client, "drowsy")
    levels = watch(client, 9.0, lambda body: body["driver"]["level"])
    assert max(levels) == 4
    assert client.app.state.outputs["haptic"].history
    assert events(client, "drowsiness")
    assert client.get("/api/v1/adas").json()["driver_source"] == "simulated"


def test_crash_signals_are_not_reported_as_a_road_hazard(client):
    ready(client)
    play(client, "crash")
    time.sleep(4.5)
    assert client.get("/api/v1/hazards").json() == []


def test_manual_hazard_report_and_bounds(client):
    body = {"type": "pothole", "lat": 23.75, "lon": 90.39}
    assert client.post("/api/v1/hazards", json=body).status_code == 201
    assert len(client.get("/api/v1/hazards").json()) == 1
    assert client.post("/api/v1/hazards", json={**body, "lat": 100}).status_code == 422
    assert client.get("/api/v1/hazards?min_lat=5&max_lat=1").status_code == 422


def test_adas_topics_on_the_live_stream(client):
    with client.websocket_connect("/ws/v1/live", headers={"host": "127.0.0.1"}) as socket:
        seen = set()
        for _ in range(100):
            seen.add(socket.receive_json()["type"])
            if {"collision", "dms", "road"} <= seen:
                break
        assert {"collision", "dms", "road"} <= seen


def test_simulated_radar_never_enters_a_recorded_scene(make_settings, tmp_path):
    path = tmp_path / "road.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 15, (640, 360))
    for _ in range(15):
        writer.write(np.zeros((360, 640, 3), np.uint8))
    writer.release()
    app = create_app(make_settings(IDAI_ROAD_VIDEO=str(path)), load_detector=FakeDetector)
    with TestClient(app, **LOCAL) as client:
        sources = set()
        end = time.monotonic() + 2.0
        while time.monotonic() < end:
            objects = client.get("/api/v1/adas").json()["collision"]["objects"]
            sources |= {item["source"] for item in objects}
            time.sleep(0.02)
        assert sources == {"camera"}
        # Even with the video not yet delivering frames, the radar stays out.
        radar = app.state.sensors.latest("radar")
        assert radar is not None and app.state.adas._usable_radar(radar.t_monotonic) is None
