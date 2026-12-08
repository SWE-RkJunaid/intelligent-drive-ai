import numpy as np
import pytest

from app.adas.dms import analyzers
from app.adas.dms.monitor import DriverMonitor, FaceObservation
from app.core.config import load_settings
from app.hal.types import CameraFrame, Sample
from app.vision.detectors import ModelError

OPEN = FaceObservation(ear=0.30, mar=0.1, pitch_deg=2.0)
SHUT = FaceObservation(ear=0.05, mar=0.1, pitch_deg=2.0)
YAWN = FaceObservation(ear=0.28, mar=0.8, pitch_deg=2.0)
NOD = FaceObservation(ear=0.30, mar=0.1, pitch_deg=28.0)


class Driver:
    def __init__(self):
        self.monitor, self.now = DriverMonitor(), 0.0

    def show(self, face, seconds):
        """Return every status seen while the face is held."""
        statuses = []
        for _ in range(round(seconds * 10)):
            self.now += 0.1
            statuses.append(self.monitor.update(face, self.now))
        return statuses


@pytest.fixture
def driver():
    calibrated = Driver()
    assert calibrated.show(OPEN, 5)[-1].calibrated
    return calibrated


def test_blinks_are_ignored(driver):
    for _ in range(10):
        assert max(s.level for s in driver.show(SHUT, 0.3)) == 0
        driver.show(OPEN, 2)


def test_closed_eyes_escalate(driver):
    levels = [s.level for s in driver.show(SHUT, 4)]
    assert levels == sorted(levels)
    assert {1, 3, 4} <= set(levels)
    assert driver.show(OPEN, 1)[-1].level < 3


def test_yawns_are_counted_once_each(driver):
    assert driver.show(YAWN, 4)[-1].yawns == 1
    for _ in range(2):
        driver.show(OPEN, 2)
        status = driver.show(YAWN, 2)[-1]
    assert (status.yawns, status.level, status.state) == (3, 2, "drowsy")


def test_head_nod_alarms_relative_to_the_drivers_posture(driver):
    status = driver.show(NOD, 2)[-1]
    assert (status.level, status.reason) == (3, "Head nodding")


def test_frequent_closure_raises_perclos(driver):
    for _ in range(15):
        driver.show(SHUT, 0.5)
        status = driver.show(OPEN, 1.5)[-1]
    assert status.perclos > 0.15
    assert status.state == "drowsy"


def test_no_face_is_unknown_never_alert(driver):
    statuses = driver.show(None, 4)
    assert {s.state for s in statuses} == {"unknown"}
    assert statuses[0].level == 0 and statuses[-1].level == 1


def test_eye_aspect_ratio():
    points = np.array([(0, 0), (10, 0), (3, -1), (3, 1), (7, -2), (7, 2)], float)
    assert analyzers.aspect_ratio(points, (0, 1, (2, 3), (4, 5))) == pytest.approx(0.3)


def test_pitch_sign():
    angle = np.radians(20)
    matrix = np.eye(4)
    matrix[1:3, 1:3] = [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
    assert analyzers.pitch_from_matrix(matrix) == pytest.approx(20)


MODEL = load_settings(env={}).dms.model
needs_model = pytest.mark.skipif(not MODEL.is_file(), reason="face model not present")


@needs_model
def test_face_model_loads_and_reports_no_face_on_a_blank_frame():
    analyzer = analyzers.MediaPipeAnalyzer(MODEL)
    frame = CameraFrame(np.zeros((360, 640, 3), np.uint8), 1)
    try:
        assert analyzer.analyze(Sample(1.0, 0, "real", True, frame)) is None
        assert analyzer.analyze(Sample(1.0, 0, "real", True, frame)) is None  # same time
    finally:
        analyzer.close()


def test_missing_face_model_is_refused(tmp_path):
    with pytest.raises(ModelError):
        analyzers.MediaPipeAnalyzer(tmp_path / "face_landmarker.task")
