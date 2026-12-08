import numpy as np
import pytest

from app.core.event_bus import EventBus
from app.fusion.vehicle_state import VehicleStateEstimator
from app.hal.manager import sample_topic
from app.hal.simulated import sensors
from app.hal.simulated.camera import SimulatedCamera
from app.hal.simulated.world import SCENARIOS, ScenarioPlayer
from app.hal.types import GpsFix, ImuReading, ObdReading, Sample


@pytest.fixture
def player(clock):
    return ScenarioPlayer(clock)


def at(player, clock, name, seconds):
    player.play(name)
    clock.now += seconds
    return player.snapshot()


def test_crash_has_all_three_signatures(player, clock):
    player.play("crash")
    clock.now += 3.1
    imu = sensors.SimulatedImu("imu", player).read().payload
    mic = sensors.SimulatedMicrophone("microphone", player).read().payload
    assert imu.accel_g[0] < -5.5
    assert mic.peak > 0.9
    clock.now += 1.0
    assert sensors.SimulatedObd("obd", player).read().payload.speed_kmh == 0


def test_pothole_is_vertical_without_a_speed_change(player, clock):
    snapshot = at(player, clock, "pothole", 3.05)
    assert snapshot.state.accel_z_g > 1.5
    assert snapshot.state.speed_kmh == 50


def test_drowsy_closes_eyes_then_yawns_then_nods(player, clock):
    assert at(player, clock, "drowsy", 7).state.eyes_open < 0.1
    assert at(player, clock, "drowsy", 11).state.yawn == 1
    assert at(player, clock, "drowsy", 16).state.head_pitch_deg > 20


def test_hard_brake_closes_on_the_lead_vehicle(player, clock):
    snapshot = at(player, clock, "hard_brake", 4)
    assert snapshot.lead_rel_speed_mps < -5
    assert snapshot.state.accel_x_g < -0.3


@pytest.mark.parametrize("name", [n for n, s in SCENARIOS.items() if s.duration_s])
def test_timed_scenarios_return_to_cruise(player, clock, name):
    assert at(player, clock, name, SCENARIOS[name].duration_s + 0.1).scenario == "cruise"


def test_gps_moves_with_distance_travelled(player, clock):
    gps = sensors.SimulatedGps("gps", player)
    first = gps.read().payload
    for _ in range(10):
        clock.now += 1.0
        later = gps.read().payload
    moved_m = (later.lat - first.lat) * sensors.METRES_PER_DEGREE
    assert moved_m == pytest.approx(50 / 3.6 * 10, rel=0.02)


def test_route_wraps_around():
    start = sensors.position_on_route(sensors.DEMO_ROUTE, 0.0)
    assert start[:2] == pytest.approx(sensors.DEMO_ROUTE[0])
    far = sensors.position_on_route(sensors.DEMO_ROUTE, 1_000_000.0)
    assert 23.74 < far[0] < 23.77 and 90.38 < far[1] < 90.41


@pytest.mark.parametrize("name", ["road_camera", "driver_camera"])
def test_camera_frames_change_with_the_scenario(player, clock, name):
    camera = SimulatedCamera(name, player, width=320, height=180)
    first = camera.read()
    scenario, seconds = ("hard_brake", 5.0) if name == "road_camera" else ("drowsy", 7.0)
    player.play(scenario)
    clock.now += seconds
    second = camera.read()
    assert first.mode == "simulated"
    assert first.payload.image.shape == (180, 320, 3)
    assert second.payload.frame_id > first.payload.frame_id
    assert not np.array_equal(first.payload.image, second.payload.image)


def publish(bus, name, clock, payload, mode="simulated", valid=True):
    bus.publish(sample_topic(name), Sample(clock.now, 0, mode, valid, payload))


def test_speed_prefers_obd_and_falls_back_to_gps(clock):
    bus = EventBus()
    estimator = VehicleStateEstimator(bus, clock)
    publish(bus, "gps", clock, GpsFix(23.0, 90.0, 47.0, 0.0, 3.0), mode="real")
    publish(bus, "obd", clock, ObdReading(50.0, 2000.0, 20.0), mode="real")
    state = estimator.state()
    assert (state.speed_kmh, state.speed_source, state.is_simulated) == (50.0, "obd", False)

    clock.now += 1.5  # OBD is now too old, GPS is still usable
    assert estimator.state().speed_source == "gps"
    clock.now += 5.0
    assert estimator.state().speed_kmh is None


def test_invalid_fix_is_ignored_and_peak_accel_is_kept(clock):
    bus = EventBus()
    estimator = VehicleStateEstimator(bus, clock)
    publish(bus, "gps", clock, GpsFix(0, 0, 0, 0, 99, has_fix=False), valid=False)
    publish(bus, "imu", clock, ImuReading((-6.0, 0.0, 1.0), (0, 0, 0)))
    clock.now += 0.3
    publish(bus, "imu", clock, ImuReading((0.0, 0.0, 1.0), (0, 0, 0)))
    state = estimator.state()
    assert state.lat is None
    assert state.accel_g == 0.0
    assert state.peak_accel_g == pytest.approx(6.0)
    assert state.is_simulated is True
