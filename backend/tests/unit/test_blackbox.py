import hashlib

import cv2
import numpy as np
import pytest

from app.blackbox.recorder import Recorder
from app.core.config import BlackboxSettings
from app.hal.types import CameraFrame, Sample
from app.storage.repositories import ClipRepository, EventRepository, TelemetryRepository


@pytest.fixture
def rig(database, tmp_path, clock):
    def factory(**options):
        config = BlackboxSettings(**{"fps": 10, "pre_s": 2, "post_s": 1, **options})
        frames = {}
        clips = ClipRepository(database)
        recorder = Recorder(config, tmp_path, frames.get, clips, clock)
        counter = iter(range(1, 10_000))

        def run(seconds, cameras=("road_camera", "driver_camera")):
            for _ in range(round(seconds * 10)):
                clock.now += 0.1
                for camera in cameras:
                    number = next(counter)
                    image = np.full((360, 640, 3), 120, np.uint8)
                    frames[camera] = Sample(
                        clock.now, 0, "simulated", True, CameraFrame(image, number)
                    )
                recorder.capture(clock.now)

        def event(kind="crash", severity="critical"):
            return EventRepository(database).add(type=kind, severity=severity, is_simulated=True)

        return recorder, clips, run, event

    return factory


def written(recorder, clock):
    recorder.finish(clock.now)
    while not recorder._jobs.empty():
        recorder.write(recorder._jobs.get())


def test_clip_holds_the_seconds_before_and_after(rig, clock, tmp_path):
    recorder, clips, run, event = rig()
    run(5)
    crash = event()
    recorder.on_event(crash)
    run(1.5)
    written(recorder, clock)
    saved = clips.find(crash.id)
    assert sorted(c.camera for c in saved) == ["driver", "road"]
    for clip in saved:
        path = tmp_path / clip.path
        assert clip.locked
        assert clip.pre_s == pytest.approx(2.0, abs=0.15)
        assert clip.post_s == pytest.approx(1.0, abs=0.15)
        assert clip.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
        video = cv2.VideoCapture(str(path))
        assert video.get(cv2.CAP_PROP_FRAME_COUNT) == pytest.approx(31, abs=2)
        video.release()


def test_a_camera_that_stops_shows_black_not_a_frozen_picture(rig, clock, tmp_path):
    recorder, clips, run, event = rig(pre_s=1, post_s=4)
    run(1, cameras=("road_camera",))
    crash = event()
    recorder.on_event(crash)
    run(0.2, cameras=("road_camera",))
    run(2.5, cameras=())
    run(0.5, cameras=("road_camera",))
    clock.now += 2
    written(recorder, clock)
    (clip,) = clips.find(crash.id)
    video = cv2.VideoCapture(str(tmp_path / clip.path))
    brightness = []
    while (read := video.read())[0]:
        brightness.append(read[1].mean())
    video.release()
    assert min(brightness) < 10 < brightness[0]


def test_only_serious_events_are_recorded_and_not_too_often(rig, clock):
    recorder, _, run, event = rig(cooldown_s=60)
    run(1)
    recorder.on_event(event("collision", "warning"))
    recorder.on_event(event("hazard", "critical"))
    assert not recorder._pending
    recorder.on_event(event("collision", "critical"))
    recorder.on_event(event("collision", "critical"))
    assert [r.locked for r in recorder._pending] == [False]


def test_the_disk_limit_removes_old_clips_but_never_crash_clips(rig, clock, tmp_path):
    recorder, clips, run, event = rig(max_gb=0.000001, cooldown_s=0)
    run(2)
    crash, warning = event(), event("collision")
    recorder.on_event(crash)
    run(1.2)
    written(recorder, clock)
    recorder.on_event(warning)
    run(1.2)
    written(recorder, clock)
    assert len(clips.find(crash.id)) == 2
    assert clips.find(warning.id) == []
    assert not (tmp_path / "clips" / warning.id).exists()


def test_stopping_saves_a_recording_in_progress(rig, clock):
    recorder, clips, run, event = rig(post_s=30)
    recorder.start()
    try:
        run(1)
        crash = event()
        recorder.on_event(crash)
    finally:
        recorder.stop()
    assert clips.find(crash.id)


def test_old_telemetry_is_removed(database):
    rows = TelemetryRepository(database)
    for at in (1000, 2000, 3000):
        rows.add(recorded_at=at, is_simulated=True)
    rows.prune(2000)
    assert [r.recorded_at for r in rows.between()] == [2000, 3000]
    assert [r.recorded_at for r in rows.between(until=2500)] == [2000]
