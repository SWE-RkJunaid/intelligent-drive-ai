"""``/ws/v1/live``: one connection streams state, alerts and, on request, video.

The driver can cancel an SOS countdown with {"type": "sos_cancel", "data": {"id": ...}}.

JSON messages use {"v", "type", "seq", "ts", "data"}. A video frame is binary:
4-byte big-endian header length, that JSON envelope, then the JPEG bytes.

Frames and state are always the newest available, so a slow client skips old ones.
Alerts are queued; a client too slow to take them is disconnected, not skipped.
"""

import asyncio
import json
import logging
import struct
from collections import deque
from dataclasses import asdict
from typing import Any

import anyio
import cv2
from fastapi import APIRouter, WebSocket
from starlette.websockets import WebSocketDisconnect

from app.api.schemas import detections_message, sensor_list
from app.core.clock import monotonic, utc_ms
from app.hal.registry import CAMERAS
from app.safety.sos import TooLate

log = logging.getLogger(__name__)
router = APIRouter()

ADAS_PERIOD_S = {"collision": 0.1, "dms": 0.1, "road": 1.0}
TOPICS = frozenset({"vehicle", "sensors", "alert", "sos", "frame", "detections", *ADAS_PERIOD_S})
DEFAULT_TOPICS = TOPICS - {"frame"}
TICK_S = 1 / 15
MAX_CLIENTS = 8
PROTOCOL = "idai.v1"
MAX_PENDING_ALERTS = 256
JPEG_QUALITY = 70


class _Client:
    def __init__(self, socket: WebSocket) -> None:
        self.socket = socket
        self.topics = DEFAULT_TOPICS
        self.alerts: deque[dict[str, Any]] = deque()  # appended from sensor threads
        self.overflowed = False
        self._seq = 0
        self._send_lock = asyncio.Lock()

    def push_alert(self, alert: dict[str, Any]) -> None:
        if len(self.alerts) >= MAX_PENDING_ALERTS:
            self.overflowed = True
        else:
            self.alerts.append(alert)

    def _envelope(self, kind: str, data: Any) -> str:
        self._seq += 1
        return json.dumps({"v": 1, "type": kind, "seq": self._seq, "ts": utc_ms(), "data": data})

    async def send(self, kind: str, data: Any) -> None:
        async with self._send_lock:
            await self.socket.send_text(self._envelope(kind, data))

    async def send_frame(self, data: dict[str, Any], jpeg: bytes) -> None:
        async with self._send_lock:
            header = self._envelope("frame", data).encode()
            await self.socket.send_bytes(struct.pack(">I", len(header)) + header + jpeg)


def _encode_jpeg(image) -> bytes | None:
    ok, buffer = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    return buffer.tobytes() if ok else None


async def _send_loop(client: _Client) -> None:
    state = client.socket.app.state
    last_vehicle = last_sensors = 0.0
    sensor_signature = None
    sent_frames: dict[str, int] = {}
    sent_detections = None
    sent_sos = None
    sent_adas = dict.fromkeys(ADAS_PERIOD_S, 0.0)
    while True:
        started = monotonic()
        if client.overflowed:
            await client.socket.close(code=1013)
            return
        while client.alerts:
            alert = client.alerts.popleft()
            if "alert" in client.topics:
                await client.send("alert", alert)
        if "sos" in client.topics:
            sos = await asyncio.to_thread(state.sos.view)
            if sos is not None and sos != sent_sos:
                sent_sos = sos
                await client.send("sos", sos)
        if "vehicle" in client.topics and started - last_vehicle >= 0.2:
            last_vehicle = started
            await client.send("vehicle", asdict(state.vehicle.state()))
        if "sensors" in client.topics:
            sensors = sensor_list(state.sensors, state.outputs)
            signature = [(item.name, item.state) for item in sensors.sensors]
            if signature != sensor_signature or started - last_sensors >= 1.0:
                sensor_signature, last_sensors = signature, started
                await client.send("sensors", sensors.model_dump())
        # Read once, so the road frame sent is the one the boxes were found in.
        result = state.vision.latest()
        if "frame" in client.topics:
            for camera in CAMERAS:
                sample = state.sensors.latest(camera)
                if sample is None:
                    continue
                frame, mode = sample.payload, sample.mode
                if camera == "road_camera" and "detections" in client.topics and result:
                    frame, mode = result.frame, result.mode
                if frame.frame_id == sent_frames.get(camera):
                    continue
                jpeg = await asyncio.to_thread(_encode_jpeg, frame.image)
                if jpeg is None:
                    continue
                sent_frames[camera] = frame.frame_id
                header = {
                    "camera": camera,
                    "frame_id": frame.frame_id,
                    "width": frame.width,
                    "height": frame.height,
                    "mode": mode,
                }
                await client.send_frame(header, jpeg)
        if "detections" in client.topics and result and result.frame.frame_id != sent_detections:
            sent_detections = result.frame.frame_id
            await client.send("detections", detections_message(result).model_dump())
        due = [
            topic
            for topic, period in ADAS_PERIOD_S.items()
            if topic in client.topics and started - sent_adas[topic] >= period
        ]
        if due:
            snapshot = state.adas.snapshot()
            parts = {
                "collision": asdict(snapshot.collision),
                "dms": {**asdict(snapshot.driver), "source": snapshot.driver_source},
                "road": asdict(snapshot.road),
            }
            for topic in due:
                sent_adas[topic] = started
                await client.send(topic, parts[topic])
        await asyncio.sleep(max(0.0, TICK_S - (monotonic() - started)))


async def _receive_loop(client: _Client) -> None:
    while True:
        message = await client.socket.receive()
        if message["type"] == "websocket.disconnect":
            return
        try:
            request = json.loads(message.get("text") or "")
            kind = request["type"]
            if kind == "ping":
                await client.send("pong", {})
            elif kind == "subscribe":
                topics = frozenset(request["data"]["topics"])
                if not topics <= TOPICS:
                    raise ValueError(f"Unknown topic. Available: {sorted(TOPICS)}")
                client.topics = topics
                await client.send("subscribed", {"topics": sorted(topics)})
            elif kind == "sos_cancel":
                incident_id = str(request["data"]["id"])
                try:
                    await asyncio.to_thread(client.socket.app.state.sos.cancel, incident_id)
                except KeyError:
                    await client.send("error", {"message": "SOS incident not found"})
                except TooLate:
                    await client.send("error", {"message": "Too late to cancel this SOS"})
            else:
                await client.send("error", {"message": "Unsupported message type"})
        except (ValueError, KeyError, TypeError) as error:
            await client.send("error", {"message": f"Invalid message: {error}"})


@router.websocket("/ws/v1/live")
async def live(socket: WebSocket) -> None:
    state = socket.app.state
    if len(state.live_clients) >= MAX_CLIENTS:
        await socket.close(code=1013)
        return
    client = _Client(socket)
    state.live_clients.add(client)
    try:
        # Echo only the plain protocol name; the one carrying the token is never sent back.
        offered = socket.scope.get("subprotocols", [])
        await socket.accept(subprotocol=PROTOCOL if PROTOCOL in offered else None)
        # Whichever loop ends first (usually on disconnect) cancels the other.
        async with anyio.create_task_group() as group:

            async def run(loop) -> None:
                try:
                    await loop(client)
                except (WebSocketDisconnect, RuntimeError, OSError):
                    pass  # sending to a client that has just left
                except Exception:
                    log.exception("Live stream failed")
                group.cancel_scope.cancel()

            group.start_soon(run, _send_loop)
            group.start_soon(run, _receive_loop)
    finally:
        state.live_clients.discard(client)
