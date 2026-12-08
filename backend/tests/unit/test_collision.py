import pytest

from app.adas.collision import CollisionAssessor, Measurement, RangeFilter, camera_measurements
from app.adas.distance import estimate_distance, focal_length_px
from app.core.config import CameraSettings, CollisionSettings
from app.hal.types import RadarTarget
from app.vision.types import Track

CAMERA = CameraSettings()
CONFIG = CollisionSettings()
FRAME = (640, 360)
FOCAL = focal_length_px(640, CAMERA.horizontal_fov_deg)


def box_at(distance, height_m=1.5, centre=320.0):
    """The box an object standing on a flat road would produce."""
    bottom = CAMERA.horizon_ratio * 360 + FOCAL * CAMERA.height_m / distance
    top = bottom - FOCAL * height_m / distance
    return (centre - 20, top, centre + 20, bottom)


@pytest.mark.parametrize("distance", [8.0, 15.0, 40.0])
def test_distance_recovers_the_geometry(distance):
    estimate = estimate_distance(box_at(distance), 1.5, FRAME, CAMERA)
    assert estimate.distance_m == pytest.approx(distance)
    assert estimate.lateral_m == pytest.approx(0.0)
    assert not estimate.low_confidence


def test_cut_off_or_inconsistent_boxes_are_low_confidence():
    assert estimate_distance((300, 100, 340, 360), 1.5, FRAME, CAMERA).low_confidence
    floating = (300, 100, 340, 170)  # barely below the horizon, but large
    assert estimate_distance(floating, 1.5, FRAME, CAMERA).low_confidence


def test_filter_finds_closing_speed():
    tracked = RangeFilter(40.0, 0.0, 0.3)
    for i in range(1, 30):
        tracked.update(40.0 - 10.0 * i * 0.1, i * 0.1, 0.3)
    assert tracked.velocity == pytest.approx(-10.0, abs=0.5)
    assert tracked.ttc_s == pytest.approx(tracked.distance / 10.0, abs=0.1)


def run(assessor, distances, *, speed=50.0, lateral=0.0, available=True):
    states = []
    for i, distance in enumerate(distances):
        at = i * 0.1
        item = Measurement("c1", "CAR", distance, lateral, at, "radar", False, 1)
        states.append(
            assessor.update([item], at, speed_kmh=speed, available=available, is_simulated=True)
        )
    return states


def approach(start=40.0, closing=8.0, seconds=4.5):
    return [max(start - closing * i * 0.1, 1.0) for i in range(int(seconds * 10))]


def test_approach_escalates_through_every_stage_in_order():
    stages = [s.stage for s in run(CollisionAssessor(CONFIG), approach())]
    first_seen = [stages.index(name) for name in ("caution", "warning", "critical")]
    assert stages[0] == "none" and first_seen == sorted(first_seen)


def test_steady_gap_and_other_lane_raise_nothing():
    assert {s.stage for s in run(CollisionAssessor(CONFIG), [30.0] * 40)} == {"none"}
    beside = run(CollisionAssessor(CONFIG), approach(), lateral=4.0)
    assert {s.stage for s in beside} == {"none"}


def test_single_bad_reading_does_not_alarm():
    distances = [30.0] * 20 + [3.0] + [30.0] * 20
    stages = {s.stage for s in run(CollisionAssessor(CONFIG), distances)}
    assert stages == {"none"}


def test_standing_still_never_sounds_an_alarm():
    stages = {s.stage for s in run(CollisionAssessor(CONFIG), approach(), speed=0.0)}
    assert stages <= {"none", "caution"}


def test_tailgating_is_a_caution():
    state = run(CollisionAssessor(CONFIG), [10.0] * 10, speed=60.0)[-1]
    assert state.tailgating and state.stage == "caution"
    assert state.headway_s == pytest.approx(0.6, abs=0.01)


def test_no_sensor_is_unavailable_not_safe():
    state = run(CollisionAssessor(CONFIG), [30.0], available=False)[0]
    assert state.stage == "unavailable"


def test_radar_replaces_camera_distance_at_the_same_bearing():
    track = Track(7, 2, "CAR", 0.9, box_at(20.0))
    near = RadarTarget(23.0, 0.5, -1.0)
    aside = RadarTarget(23.0, 25.0, 0.0)
    measurements, unmatched = camera_measurements(
        (track,), FRAME, 1.0, CAMERA, CONFIG.object_heights_m, (near, aside)
    )
    (item,) = measurements
    assert (item.source, item.distance_m, item.track_id) == ("camera+radar", 23.0, 7)
    assert unmatched == [aside]


def test_radar_only_targets_keep_their_identity():
    assessor = CollisionAssessor(CONFIG)
    first = assessor.radar_measurements([RadarTarget(30.0, 0.0, 0)], 0.0)[0]
    second = assessor.radar_measurements([RadarTarget(29.4, 0.2, 0)], 0.1)[0]
    other = assessor.radar_measurements([RadarTarget(60.0, 0.0, 0)], 0.2)[0]
    assert first.key == second.key != other.key


def test_ttc_limits_must_be_ordered():
    with pytest.raises(ValueError):
        CollisionSettings(ttc_critical_s=3.0)
