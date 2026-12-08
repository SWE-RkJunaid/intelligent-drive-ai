import json
import struct

import cv2
import numpy as np
import pytest
from starlette.websockets import WebSocketDisconnect

from tests.conftest import wait_for

LOCAL_HOST = {"host": "127.0.0.1"}


def connect(client, **headers):
    return client.websocket_connect("/ws/v1/live", headers={**LOCAL_HOST, **headers})


def ready(client):
    def all_ok():
        listed = client.get("/api/v1/sensors").json()["sensors"]
        return all(sensor["state"] == "ok" for sensor in listed)

    assert wait_for(all_ok)


def until(socket, wanted):
    for _ in range(200):
        message = socket.receive_json()
        if message["type"] == wanted:
            return message
    raise AssertionError(f"no '{wanted}' message")


def test_all_sensors_run_and_report_as_simulated(client):
    ready(client)
    body = client.get("/api/v1/sensors").json()
    assert len(body["sensors"]) == 7
    assert {s["mode"] for s in body["sensors"]} == {"simulated"}
    assert {o["name"] for o in body["outputs"]} == {"buzzer", "display", "haptic"}


def test_scenario_endpoint(client):
    assert client.get("/api/v1/sim/scenario").json()["active"] == "cruise"
    played = client.post("/api/v1/sim/scenario", json={"name": "crash"})
    assert played.json()["active"] == "crash"
    assert client.post("/api/v1/sim/scenario", json={"name": "x"}).status_code == 422


def test_scenario_refuses_foreign_web_page(client):
    response = client.post(
        "/api/v1/sim/scenario", json={"name": "crash"}, headers={"origin": "https://evil.example"}
    )
    assert response.status_code == 403


@pytest.mark.parametrize("origin", ["https://evil.example", "null"])
def test_foreign_web_page_cannot_open_the_stream(client, origin):
    with pytest.raises(WebSocketDisconnect) as refused:
        with connect(client, origin=origin):
            pass
    assert refused.value.code == 1008


def test_local_dashboard_gets_state_without_video_by_default(client):
    ready(client)
    with connect(client, origin="http://localhost:5173") as socket:
        vehicle = until(socket, "vehicle")["data"]
        assert vehicle["speed_source"] == "obd" and vehicle["is_simulated"] is True
        assert len(until(socket, "sensors")["data"]["sensors"]) == 7
        for _ in range(20):
            assert "text" in socket.receive()


def test_video_frames_after_subscribing(client):
    ready(client)
    with connect(client) as socket:
        socket.send_json({"type": "subscribe", "data": {"topics": ["frame"]}})
        until(socket, "subscribed")
        cameras = set()
        while len(cameras) < 2:
            # A state message already on its way may still arrive after subscribing.
            packet = socket.receive().get("bytes")
            if packet is None:
                continue
            length = struct.unpack(">I", packet[:4])[0]
            header = json.loads(packet[4 : 4 + length])
            jpeg = np.frombuffer(packet[4 + length :], np.uint8)
            assert cv2.imdecode(jpeg, cv2.IMREAD_COLOR).shape == (360, 640, 3)
            cameras.add(header["data"]["camera"])
        assert cameras == {"road_camera", "driver_camera"}


def test_alerts_reach_connected_clients(client):
    with connect(client) as socket:
        until(socket, "vehicle")
        client.app.state.bus.publish("alert", {"message": "test"})
        assert until(socket, "alert")["data"] == {"message": "test"}


def test_ping_and_bad_messages(client):
    with connect(client) as socket:
        socket.send_json({"type": "ping"})
        until(socket, "pong")
        for bad in ("not json", "[]", '{"type": "subscribe", "data": {"topics": ["x"]}}'):
            socket.send_text(bad)
            assert "Invalid message" in until(socket, "error")["data"]["message"]
        socket.send_json({"type": "launch"})
        assert "Unsupported" in until(socket, "error")["data"]["message"]
    assert wait_for(lambda: not client.app.state.live_clients)


def test_vision_endpoint_and_stream_use_matching_frames(client):
    ready(client)
    assert wait_for(lambda: client.get("/api/v1/vision").json()["state"] == "ok")
    with connect(client) as socket:
        socket.send_json({"type": "subscribe", "data": {"topics": ["frame", "detections"]}})
        until(socket, "subscribed")
        road_frames, message = set(), None
        for _ in range(200):
            packet = socket.receive()
            if packet.get("bytes"):
                length = struct.unpack(">I", packet["bytes"][:4])[0]
                data = json.loads(packet["bytes"][4 : 4 + length])["data"]
                if data["camera"] == "road_camera":
                    road_frames.add(data["frame_id"])
                continue
            body = json.loads(packet["text"])
            if body["type"] == "detections" and body["data"]["tracks"]:
                message = body["data"]
                break
        assert message and message["frame_id"] in road_frames
        assert message["tracks"][0]["name"] == "CAR"
        assert message["mode"] == "simulated"
