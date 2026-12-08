import time

import pytest
from fastapi.testclient import TestClient

from app.core.config import load_settings
from app.main import create_app
from app.safety import services
from app.storage.database import Database
from app.vision.types import Detection

LOCAL = {"base_url": "http://127.0.0.1", "client": ("127.0.0.1", 50000)}


class FakeDetector:
    """Stands in for the model so that most tests do not need the weights."""

    backend = "fake"
    provider = "test"
    names = ("BIKE", "BUS", "CAR", "MAN", "TRUCK")

    def detect(self, image, min_conf):
        return [Detection(2, "CAR", 0.9, (10.0, 20.0, 110.0, 90.0))]


@pytest.fixture(autouse=True)
def no_real_map_requests(monkeypatch):
    def refuse(*_):
        raise AssertionError("a test tried to reach the real map service")

    monkeypatch.setattr(services, "overpass_fetch", refuse)


@pytest.fixture
def make_settings(tmp_path):
    def factory(**env):
        defaults = {"IDAI_DATA_DIR": str(tmp_path / "data"), "IDAI_SERVICES": "off"}
        return load_settings(env={**defaults, **env})

    return factory


@pytest.fixture
def settings(make_settings):
    return make_settings()


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings, load_detector=FakeDetector), **LOCAL) as test_client:
        yield test_client


@pytest.fixture
def database(tmp_path):
    db = Database(tmp_path / "test.db")
    db.migrate()
    yield db
    db.close()


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return FakeClock()


def wait_for(condition, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False
