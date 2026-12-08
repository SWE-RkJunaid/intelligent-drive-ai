import numpy as np
import pytest

from app.adas.distance import estimate_distance
from app.core.config import CameraSettings
from app.core.event_bus import EventBus
from app.hal.types import CameraFrame, Sample
from app.vision.pipeline import VisionPipeline
from app.vision.types import Detection


class Recorder:
    backend, provider = "fake", "test"

    def detect(self, image, min_conf):
        self.shape = image.shape[:2]
        return [Detection(2, "CAR", 0.9, (10.0, 20.0, 50.0, 60.0))]


def run(**options):
    detector = Recorder()
    pipeline = VisionPipeline(lambda: detector, lambda: None, EventBus(), conf=0.3, **options)
    frame = CameraFrame(np.zeros((360, 640, 3), np.uint8), 1)
    for at in (1.0, 1.1):  # the tracker confirms an object on its second sighting
        pipeline.process(detector, Sample(at, 0, "replay", True, frame))
    return detector, pipeline._result


def test_only_the_road_area_is_searched_and_boxes_stay_in_frame_pixels():
    detector, result = run(roi=(0.25, 0.1, 0.75, 0.5))
    assert detector.shape == (144, 320)
    assert result.frame.width == 640
    assert result.tracks[0].xyxy == pytest.approx((170.0, 56.0, 210.0, 96.0))


def test_the_whole_frame_is_searched_by_default():
    detector, result = run()
    assert detector.shape == (360, 640)
    assert result.tracks[0].xyxy == pytest.approx((10.0, 20.0, 50.0, 60.0))


def test_a_box_cut_by_the_road_area_is_low_confidence():
    camera = CameraSettings(roi=(0.0, 0.1, 1.0, 0.5), horizon_ratio=0.2)
    cut = estimate_distance((300.0, 120.0, 340.0, 180.0), 1.5, (640, 360), camera)
    assert cut.low_confidence


@pytest.mark.parametrize("roi", ["0.5,0,0.5,1", "0,0,1.2,1", "0,0,1", "a,0,1,1"])
def test_a_wrong_road_area_stops_start_up(make_settings, roi):
    with pytest.raises(ValueError):
        make_settings(IDAI_ROAD_ROI=roi)


def test_the_road_area_can_be_set_for_one_run(make_settings):
    assert make_settings(IDAI_ROAD_ROI="0.2,0.1,0.7,0.4").camera.roi == (0.2, 0.1, 0.7, 0.4)


def test_filling_boxes_are_ignored_only_when_asked():
    # The fake box is 40 px wide, in an area 64 px wide.
    roi = (0.0, 0.0, 0.1, 1.0)
    assert run(roi=roi)[1].tracks
    assert not run(roi=roi, max_box_width=0.6)[1].tracks
