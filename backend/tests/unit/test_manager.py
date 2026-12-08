import threading

import pytest

from app.core.event_bus import EventBus
from app.hal.interfaces import SensorAdapter
from app.hal.manager import SENSOR_STATE_TOPIC, SensorManager, SensorWorker
from app.hal.types import ObdReading
from tests.conftest import wait_for


class Scripted(SensorAdapter):
    mode = "real"
    driver = "test.scripted"

    def __init__(self, script):
        super().__init__("obd")
        self.script = script

    def sample(self):
        if self.script.get("fail"):
            raise RuntimeError("unplugged")
        if self.script.pop("hang", False):  # only one call hangs
            self.script["release"].wait(5)
        return ObdReading(10.0, 900.0, 5.0)

    def stop(self):
        self.script["stopped"] = self.script.get("stopped", 0) + 1


@pytest.fixture
def script():
    return {"release": threading.Event()}


def make_worker(script):
    return SensorWorker(lambda: Scripted(script), 100, EventBus(), backoff_s=(0.01, 0.02))


def test_failed_sensor_goes_offline_and_recovers(script):
    worker = make_worker(script)
    worker.start()
    try:
        assert wait_for(lambda: worker.status().state == "ok")
        script["fail"] = True
        assert wait_for(lambda: worker.status().state == "offline")
        assert worker.status().error == "unplugged"
        assert worker.status().info.mode == "real"  # never swapped for a simulator
        script["fail"] = False
        assert wait_for(lambda: worker.status().state == "ok")
        assert worker.status().restarts >= 1
    finally:
        worker.stop()


def test_hung_driver_is_replaced(script):
    worker = make_worker(script)
    worker.start()
    try:
        assert wait_for(lambda: worker.status().state == "ok")
        script["hang"] = True
        assert wait_for(lambda: worker.restart_if_stalled(0.1))
        assert wait_for(lambda: worker.status().state == "ok")
        stopped_before = script.get("stopped", 0)
        script["release"].set()  # the abandoned thread wakes and releases its adapter
        assert wait_for(lambda: script.get("stopped", 0) > stopped_before)
        assert worker.status().restarts == 1
    finally:
        script["release"].set()
        worker.stop()


def test_manager_announces_offline_and_recovery(script):
    bus, changes = EventBus(), []
    bus.subscribe(SENSOR_STATE_TOPIC, lambda change: changes.append(change[1].state))
    manager = SensorManager(
        {"obd": lambda: Scripted(script)},
        {"obd": 100},
        bus,
        check_every_s=0.02,
        startup_grace_s=0.0,
    )
    manager.start()
    try:
        assert wait_for(lambda: "ok" in changes)
        script["fail"] = True
        assert wait_for(lambda: changes[-1] == "offline")
        script["fail"] = False
        assert wait_for(lambda: changes[-1] == "ok")
    finally:
        manager.stop()
