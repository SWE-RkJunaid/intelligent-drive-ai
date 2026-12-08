import hashlib
import json

import numpy as np
import pytest

from app.core.config import load_settings
from app.core.event_bus import EventBus
from app.hal.types import CameraFrame, Sample
from app.vision import detectors
from app.vision.pipeline import VISION_STATE_TOPIC, VisionPipeline
from app.vision.tracker import Tracker, iou
from app.vision.types import Detection
from tests.conftest import FakeDetector, wait_for

NAMES = ("BIKE", "BUS", "CAR", "MAN", "TRUCK")


def car(x, conf=0.8, name="CAR", class_id=2):
    return Detection(class_id, name, conf, (x, 100.0, x + 80.0, 160.0))


@pytest.mark.parametrize("resize", ["stretch", "letterbox"])
def test_boxes_map_back_to_the_original_frame(resize):
    image = np.zeros((360, 640, 3), np.uint8)
    square, transform = detectors.prepare(image, 512, resize)
    assert square.shape == (512, 512, 3)
    scale_x, scale_y, pad_x, pad_y = transform
    wanted = (64.0, 36.0, 320.0, 180.0)
    row = [
        wanted[0] * scale_x + pad_x,
        wanted[1] * scale_y + pad_y,
        wanted[2] * scale_x + pad_x,
        wanted[3] * scale_y + pad_y,
        0.9,
        2,
    ]
    (found,) = detectors.to_detections([row], transform, image.shape, NAMES, 0.314)
    assert found.name == "CAR"
    assert found.xyxy == pytest.approx(wanted, abs=0.5)


def test_weak_unknown_and_empty_rows_are_dropped():
    rows = [[0, 0, 10, 10, 0.2, 2], [0, 0, 10, 10, 0.9, 7], [5, 5, 5, 9, 0.9, 2], [0] * 6]
    assert detectors.to_detections(rows, (1, 1, 0, 0), (100, 100, 3), NAMES, 0.314) == []


def test_class_names_come_from_data_yaml(tmp_path):
    data = tmp_path / "data.yaml"
    data.write_text("names: ['BIKE', 'BUS']\n")
    assert detectors.load_class_names(data) == ("BIKE", "BUS")
    data.write_text("names: {1: BUS, 0: BIKE}\n")
    assert detectors.load_class_names(data) == ("BIKE", "BUS")
    with pytest.raises(detectors.ModelError):
        detectors.load_class_names(tmp_path / "missing.yaml")


def test_changed_model_file_is_refused(tmp_path):
    model = tmp_path / "best.onnx"
    model.write_bytes(b"original")
    with pytest.raises(detectors.ModelError, match="manifest"):
        detectors.verify_checksum(model)
    digest = hashlib.sha256(b"original").hexdigest()
    (tmp_path / "manifest.json").write_text(json.dumps({"sha256": {"best.onnx": digest}}))
    detectors.verify_checksum(model)
    model.write_bytes(b"swapped")
    with pytest.raises(detectors.ModelError, match="does not match"):
        detectors.verify_checksum(model)


def test_tracker_keeps_one_id_for_a_moving_car():
    tracker = Tracker(0.314)
    assert tracker.update([car(100)], 0.0) == []  # needs a second sighting
    ids = {tracker.update([car(100 + 10 * i)], i * 0.1)[0].id for i in range(1, 10)}
    assert len(ids) == 1


def test_weak_detection_continues_but_never_starts_a_track():
    tracker = Tracker(0.314)
    for i in range(3):
        assert tracker.update([car(400, conf=0.27)], i * 0.1) == []
    tracker.update([car(100)], 1.0)
    tracker.update([car(102)], 1.1)
    (track,) = tracker.update([car(104, conf=0.27)], 1.2)
    assert track.conf == 0.27


def test_tracker_reports_only_what_it_sees_and_forgets():
    tracker = Tracker(0.314, max_lost_s=0.5)
    tracker.update([car(100)], 0.0)
    first = tracker.update([car(100)], 0.1)[0].id
    assert tracker.update([], 0.2) == []
    assert tracker.update([car(100)], 0.3)[0].id == first
    tracker.update([car(100)], 2.0)
    assert tracker.update([car(100)], 2.1)[0].id != first


def test_class_is_decided_by_confidence_weighted_votes():
    tracker = Tracker(0.314)
    tracker.update([car(100, 0.9, "TRUCK", 4)], 0.0)
    tracker.update([car(101, 0.9, "TRUCK", 4)], 0.1)
    (track,) = tracker.update([car(102, 0.4, "BUS", 1)], 0.2)
    assert track.name == "TRUCK"


def test_a_long_standing_label_is_corrected_quickly():
    tracker = Tracker(0.314)
    for i in range(60):
        tracker.update([car(100, 0.9)], i * 0.1)
    for i in range(60, 64):
        (track,) = tracker.update([car(100, 0.75, "BIKE", 0)], i * 0.1)
    assert track.name == "BIKE"


def test_iou():
    assert iou((0, 0, 10, 10), (0, 0, 10, 10)) == 1.0
    assert iou((0, 0, 10, 10), (20, 20, 30, 30)) == 0.0


def frame_sample(frame_id, age=0.0):
    from app.core.clock import monotonic

    frame = CameraFrame(np.zeros((90, 160, 3), np.uint8), frame_id)
    return Sample(monotonic() - age, 0, "replay", True, frame)


def test_missing_model_means_offline_not_a_substitute():
    bus, failures = EventBus(), []
    bus.subscribe(VISION_STATE_TOPIC, failures.append)

    def load():
        raise detectors.ModelError("Missing model file best.onnx")

    pipeline = VisionPipeline(load, lambda: frame_sample(1), bus, conf=0.314)
    pipeline.start()
    assert wait_for(lambda: pipeline.status().state == "offline")
    pipeline.stop()
    assert pipeline.latest() is None
    assert failures == ["Missing model file best.onnx"]


def test_repeated_errors_go_offline_once_and_hide_old_boxes():
    class Breaking(FakeDetector):
        broken = False

        def detect(self, image, min_conf):
            if self.broken:
                raise RuntimeError("boom")
            return super().detect(image, min_conf)

    bus, failures, detector = EventBus(), [], Breaking()
    bus.subscribe(VISION_STATE_TOPIC, failures.append)
    pipeline = VisionPipeline(lambda: detector, lambda: None, bus, conf=0.314)
    pipeline.process(detector, frame_sample(1))
    assert pipeline.latest() is not None
    detector.broken = True
    for i in range(2, 10):
        pipeline.process(detector, frame_sample(i))
    assert pipeline.latest() is None
    assert failures == ["boom"]


def test_stale_result_is_not_reported():
    pipeline = VisionPipeline(FakeDetector, lambda: None, EventBus(), conf=0.314)
    pipeline.process(FakeDetector(), frame_sample(1, age=5.0))
    assert pipeline.latest() is None


def test_road_video_replaces_the_camera_and_is_marked():
    settings = load_settings(env={"IDAI_ROAD_VIDEO": "data/media/road.mp4"})
    road = settings.sensors["road_camera"]
    assert road.driver == "opencv.video_file"
    assert road.options == {"path": "data/media/road.mp4"}


# The tests below use your real files and are skipped where they are absent.
VISION = load_settings(env={}).vision
needs_model = pytest.mark.skipif(not VISION.onnx.is_file(), reason="model files not present")


@needs_model
def test_exported_model_loads_with_the_expected_classes():
    detector = detectors.OnnxDetector(VISION.onnx, VISION.data, imgsz=VISION.imgsz)
    assert detector.names == NAMES
    assert detector.detect(np.zeros((360, 640, 3), np.uint8), VISION.conf) == []


@needs_model
def test_wrong_class_list_is_refused(tmp_path):
    wrong = tmp_path / "data.yaml"
    wrong.write_text("names: [CAR, BUS, BIKE, MAN, TRUCK]\n")
    with pytest.raises(detectors.ModelError, match="do not match"):
        detectors.OnnxDetector(VISION.onnx, wrong, imgsz=VISION.imgsz)
