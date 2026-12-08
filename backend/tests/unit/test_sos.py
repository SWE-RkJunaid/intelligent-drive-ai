import json

import pytest

from app.core.event_bus import EventBus
from app.fusion.vehicle_state import VehicleStateEstimator
from app.hal.types import GpsFix, ImuReading, Sample
from app.safety.alerts import AlertArbiter
from app.safety.services import ServiceFinder
from app.safety.sos import SosService, TooLate
from app.storage.repositories import EventRepository, SosRepository, TripRepository


class RealChannel:
    """Stands in for a future real channel; fails while ``down``."""

    name = "test-real"
    real = True

    def __init__(self):
        self.sent, self.down = [], False

    def send(self, payload):
        if self.down:
            raise OSError("no network")
        self.sent.append(payload)


@pytest.fixture
def build(database, make_settings, tmp_path, clock):
    def factory(mode="real", simulation=False):
        settings = make_settings().model_copy(update={"simulation": simulation})
        bus = EventBus()
        vehicle = VehicleStateEstimator(bus, clock)
        real = RealChannel()
        trip = TripRepository(database).start("V1", "test")
        sos = SosService(
            settings,
            bus,
            vehicle,
            AlertArbiter({}, clock),
            EventRepository(database),
            SosRepository(database),
            ServiceFinder(settings.services, tmp_path / "cache.json"),
            trip.id,
            real=real,
            clock=clock,
        )

        def sensor(name, payload):
            bus.publish(f"sample.{name}", Sample(clock.now, 0, mode, True, payload))

        sensor("gps", GpsFix(23.75, 90.39, 40.0, 0.0, 3.0))
        return sos, real, sensor

    return factory


def crash(sos, sensor, clock):
    sensor("imu", ImuReading((-9.0, 0.0, 1.0), (0.0, 0.0, 0.0)))
    sos.step(clock.now)
    return sos.view()


def test_countdown_then_send(build, clock, database):
    sos, real, sensor = build()
    view = crash(sos, sensor, clock)
    assert view["contacts_someone"]
    assert (view["state"], view["seconds_remaining"], view["severity"]) == (
        "countdown",
        15,
        "critical",
    )
    clock.now += 14.9
    sos.step(clock.now)
    assert not real.sent
    clock.now += 0.2
    sos.step(clock.now)
    assert sos.view()["state"] == "sent"
    (payload,) = real.sent
    assert (payload["position"]["lat"], payload["position"]["lon"]) == (23.75, 90.39)
    assert not {"medical_profile", "contacts"} & set(payload)
    with pytest.raises(TooLate):
        sos.cancel(view["id"])
    stored = EventRepository(database).list(type="crash")[0]
    assert json.loads(stored.details_json)["sos_state"] == "sent"


def test_cancel_stops_the_send_and_may_be_repeated(build, clock):
    sos, real, sensor = build()
    incident = crash(sos, sensor, clock)["id"]
    sos.cancel(incident)
    sos.cancel(incident)
    clock.now += 60
    sos.step(clock.now)
    assert not real.sent and not sos.mock.sent
    with pytest.raises(KeyError):
        sos.cancel("nothing")


@pytest.mark.parametrize(
    "mode, simulation", [("simulated", False), ("replay", False), ("real", True)]
)
def test_simulated_data_never_reaches_a_real_channel(build, clock, mode, simulation):
    sos, real, sensor = build(mode, simulation)
    crash(sos, sensor, clock)
    clock.now += 16
    sos.step(clock.now)
    assert not real.sent
    assert sos.view()["contacts_someone"] is False
    (payload,) = sos.mock.sent
    assert payload["is_simulated"]


def test_a_failed_send_is_queued_and_retried(build, clock, database):
    sos, real, sensor = build()
    real.down = True
    incident = crash(sos, sensor, clock)["id"]
    clock.now += 16
    sos.step(clock.now)
    assert sos.view()["state"] == "queued"
    real.down = False
    clock.now += 6
    sos.step(clock.now)
    assert sos.view()["state"] == "sent" and len(real.sent) == 1
    (dispatch,) = SosRepository(database).dispatches(incident)
    assert (dispatch.attempts, dispatch.status) == (2, "sent")


def test_one_countdown_at_a_time(build, clock):
    sos, _, sensor = build()
    first = crash(sos, sensor, clock)["id"]
    assert sos.manual().id == first


def test_a_restart_reports_the_interrupted_sos(build, clock, database):
    sos, _, sensor = build()
    incident = crash(sos, sensor, clock)["id"]
    again, _, _ = build()
    again.start()
    again.stop()
    assert SosRepository(database).get(incident).state == "interrupted"
    assert "not sent" in EventRepository(database).list(type="system")[0].details_json
