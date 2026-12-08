import cv2
import numpy as np
import pytest

from app.core.event_bus import EventBus
from app.hal.hardware import webcam
from app.hal.notices import watch_sensor_state
from app.hal.registry import build_outputs, sensor_factories
from app.hal.replay.video import VideoFileCamera
from app.hal.simulated.world import ScenarioPlayer
from app.hal.types import SensorInfo
from app.safety.alerts import AlertArbiter
from app.storage.repositories import EventRepository, TripRepository


class FakeCapture:
    opened = True

    def __init__(self, _index):
        self.released = False

    def isOpened(self):
        return self.opened

    def set(self, *_):
        return True

    def read(self):
        return True, np.zeros((720, 1280, 3), np.uint8)

    def release(self):
        self.released = True


def test_webcam_is_real_and_downscales(monkeypatch):
    monkeypatch.setattr(webcam.cv2, "VideoCapture", FakeCapture)
    camera = webcam.WebcamCamera("driver_camera")
    camera.start()
    sample = camera.read()
    camera.stop()
    assert sample.mode == "real"
    assert (sample.payload.width, sample.payload.height) == (640, 360)


def test_missing_webcam_raises(monkeypatch):
    monkeypatch.setattr(webcam.cv2, "VideoCapture", FakeCapture)
    monkeypatch.setattr(FakeCapture, "opened", False)
    with pytest.raises(RuntimeError, match="Cannot open camera"):
        webcam.WebcamCamera("driver_camera").start()


def numbered_video(path, frames, fps):
    """Frame n is a flat grey of brightness n * 20, so it can be told apart."""
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (64, 48))
    for index in range(frames):
        writer.write(np.full((48, 64, 3), index * 20, np.uint8))
    writer.release()
    return str(path)


def frame_number(sample):
    return round(float(sample.payload.image.mean()) / 20)


def test_video_file_follows_its_own_clock_and_loops(tmp_path):
    now = [100.0]
    path = numbered_video(tmp_path / "clip.avi", frames=10, fps=30)
    camera = VideoFileCamera("road_camera", path, clock=lambda: now[0])
    camera.start()
    seen = []
    for _ in range(7):  # polled at 15 Hz: every second frame of a 30 fps video
        sample = camera.read()
        seen.append(frame_number(sample))
        assert sample.mode == "replay"
        assert sample.payload.width == 64
        now[0] += 1 / 15
    camera.stop()
    assert seen == [0, 2, 4, 6, 8, 0, 2]


def test_video_file_gives_nothing_before_the_next_frame_is_due(tmp_path):
    now = [0.0]
    path = numbered_video(tmp_path / "clip.avi", frames=3, fps=10)
    camera = VideoFileCamera("road_camera", path, clock=lambda: now[0])
    camera.start()
    assert camera.read() is not None
    now[0] = 0.05
    assert camera.read() is None
    now[0] = 0.1
    assert frame_number(camera.read()) == 1
    camera.stop()


def test_vehicle_profile_refuses_simulators(settings):
    vehicle = settings.model_copy(update={"simulation": False})
    with pytest.raises(ValueError, match="not a simulation"):
        sensor_factories(vehicle, ScenarioPlayer())
    with pytest.raises(ValueError, match="not a simulation"):
        build_outputs(vehicle, EventBus())


@pytest.mark.parametrize(
    "name, update, error",
    [
        ("gps", {"driver": "simulated.nothing"}, ValueError),
        ("gps", {"driver": "simulated.imu"}, ValueError),
        ("road_camera", {"options": {"widht": 320}}, TypeError),
    ],
)
def test_wrong_driver_configuration_fails_at_startup(settings, name, update, error):
    sensors = {name: settings.sensors[name].model_copy(update=update)}
    with pytest.raises(error):
        sensor_factories(settings.model_copy(update={"sensors": sensors}), ScenarioPlayer())


def test_webcam_profile_loads_without_opening_the_camera(make_settings):
    settings = make_settings(IDAI_PROFILE="mac-webcam")
    factories = sensor_factories(settings, ScenarioPlayer())
    assert factories["driver_camera"]().info().mode == "real"
    assert factories["road_camera"]().info().mode == "simulated"


def test_offline_sensor_is_announced_and_recorded_once(database, settings):
    bus, alerts = EventBus(), []
    bus.subscribe("alert", alerts.append)
    outputs = build_outputs(settings, bus)
    events = EventRepository(database)
    trip = TripRepository(database).start("V1", "mac-sim")
    watch_sensor_state(bus, events, AlertArbiter(outputs), trip.id)

    class Status:
        info = SensorInfo("gps", "gps", "real", "test")
        error = "unplugged"

        def __init__(self, state):
            self.state = state

    for state in ("ok", "offline", "degraded", "offline", "ok"):
        bus.publish("sensor.state", (None, Status(state)))

    assert [a["message"] for a in alerts] == ["gps is offline", "gps recovered"]
    assert list(outputs["buzzer"].history) == [("sensor_offline", 30)]
    assert sorted(e.severity for e in events.list(type="sensor")) == ["info", "warning"]
