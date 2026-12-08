import json
from dataclasses import asdict

import numpy as np

from app.adas.hazards.impact import ImpactDetector
from app.adas.hazards.visibility import VisibilityFilter, analyze_visibility
from app.hal.types import Alert, ImuReading
from app.safety.alerts import AlertArbiter, Condition
from app.storage.repositories import HazardRepository


def imu(x=0.0, z=1.0):
    return ImuReading((x, 0.0, z), (0.0, 0.0, 0.0))


def test_jolt_while_moving_is_one_impact():
    detector = ImpactDetector(0.8)
    assert detector.update(imu(z=2.8), 50.0, 1.0).peak_g == 1.8
    assert detector.update(imu(z=0.1), 50.0, 1.1) is None  # same event
    assert detector.update(imu(z=2.8), 50.0, 3.0) is not None


def test_parked_braking_and_crash_are_not_road_impacts():
    detector = ImpactDetector(0.8)
    assert detector.update(imu(z=2.8), 0.0, 1.0) is None  # door slam
    assert detector.update(imu(z=2.8), None, 2.0) is None
    assert detector.update(imu(x=-0.7), 50.0, 3.0) is None  # hard brake
    assert detector.update(imu(x=-6.0), 50.0, 4.0) is None  # crash
    assert detector.update(imu(z=2.8), 50.0, 5.0) is None  # still part of the crash


def test_visibility_rules():
    night = np.full((90, 160, 3), 15, np.uint8)
    fog = np.full((90, 160, 3), 190, np.uint8)
    clear = np.zeros((90, 160, 3), np.uint8)
    clear[:, 80:] = 230
    assert analyze_visibility(night).condition == "night"
    assert analyze_visibility(fog).condition == "fog"
    assert analyze_visibility(clear).condition == "clear"


def test_condition_needs_agreement():
    smoothed = VisibilityFilter(window=5)
    assert not smoothed.update("fog") or smoothed.condition == "fog"
    smoothed = VisibilityFilter(window=5)
    for value in ("clear", "clear", "fog", "clear"):
        smoothed.update(value)
    assert smoothed.condition == "clear"
    for _ in range(3):
        smoothed.update("fog")
    assert smoothed.condition == "fog"


def test_hazards_merge_nearby_and_keep_simulated_apart(database):
    hazards = HazardRepository(database)

    def add(lat, simulated=False, kind="road_impact"):
        return hazards.upsert(
            type=kind,
            lat=lat,
            lon=90.0,
            confidence=0.5,
            source="imu",
            is_simulated=simulated,
            merge_radius_m=15,
        )

    first = add(23.75)
    assert add(23.75005).id == first.id  # about 6 m away
    assert add(23.751).id != first.id  # about 110 m away
    assert add(23.75, simulated=True).id != first.id
    assert add(23.75, kind="fog").id != first.id
    stored = {h.id: h.sightings for h in hazards.list((23.7, 89.9, 23.8, 90.1))}
    assert stored[first.id] == 2 and len(stored) == 4


class Output:
    def __init__(self):
        self.calls = []

    def show(self, alert):
        self.calls.append(("show", alert.message))

    def play(self, pattern, priority):
        self.calls.append(("play", pattern))

    def vibrate(self, level, duration):
        self.calls.append(("vibrate", level))


def condition(message, priority, pattern, repeat=None):
    return Condition(Alert("warning", "test", message, True), priority, pattern, repeat)


def test_only_the_most_urgent_condition_sounds(clock):
    out = Output()
    arbiter = AlertArbiter({"buzzer": out, "display": out}, clock)
    arbiter.set("drowsiness", condition("drowsy", 60, "chime"))
    arbiter.set("collision", condition("crash ahead", 90, "critical", repeat=0.5))
    arbiter.set("drowsiness", condition("drowsy", 60, "chime"))  # stays quiet
    assert [c for c in out.calls if c[0] == "play"] == [("play", "chime"), ("play", "critical")]
    clock.now += 0.6
    arbiter.tick()
    assert out.calls[-1] == ("play", "critical")
    arbiter.clear("collision")
    assert arbiter.current().message == "drowsy"
    assert out.calls[-1] == ("play", "chime")


def test_broken_display_does_not_silence_the_buzzer():
    class Broken(Output):
        def show(self, alert):
            raise RuntimeError("no screen")

    buzzer = Output()
    arbiter = AlertArbiter({"display": Broken(), "buzzer": buzzer})
    arbiter.set("collision", condition("x", 90, "critical"))
    assert buzzer.calls == [("play", "critical")]


def test_a_night_scene_with_tail_lights_can_be_sent_as_json():
    image = np.zeros((360, 640, 3), np.uint8)
    image[250:260, 300:310] = (0, 0, 255)  # one red lamp
    result = analyze_visibility(image)
    assert (result.condition, result.tail_lights) == ("night", 1)
    json.dumps(asdict(result))
