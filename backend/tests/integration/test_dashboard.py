import base64

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import create_app
from tests.conftest import LOCAL, FakeDetector

TOKEN = "a-test-token-of-enough-length!"


@pytest.fixture
def app(make_settings, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<title>dashboard</title>")
    (dist / "assets" / "app.js").write_text("// code")
    (tmp_path / "secret.txt").write_text("not served")
    settings = make_settings(IDAI_API_TOKEN=TOKEN)
    server = settings.server.model_copy(update={"dashboard_dir": dist})
    return create_app(settings.model_copy(update={"server": server}), load_detector=FakeDetector)


def protocol(token):
    return "bearer." + base64.urlsafe_b64encode(token.encode()).decode().rstrip("=")


def test_dashboard_files_are_public_but_data_is_not(app):
    with TestClient(app, **LOCAL) as client:
        page = client.get("/")
        assert "dashboard" in page.text
        assert "default-src 'self'" in page.headers["content-security-policy"]
        assert client.get("/assets/app.js").status_code == 200
        assert client.get("/api/v1/events").status_code == 401
        assert client.post("/").status_code == 401
        for path in ("/assets/../../secret.txt", "/assets/%2e%2e/%2e%2e/secret.txt"):
            assert "not served" not in client.get(path).text
        response = client.get("/assets/%2e%2e/api/v1/events")
        assert response.status_code in (401, 404)


def test_live_stream_takes_the_token_as_a_subprotocol(app):
    with TestClient(app, **LOCAL) as client:
        offered = ["idai.v1", protocol(TOKEN)]
        with client.websocket_connect("/ws/v1/live", subprotocols=offered) as socket:
            assert socket.accepted_subprotocol == "idai.v1"
            assert socket.receive_json()["type"]
        for wrong in (
            ["idai.v1"],
            ["idai.v1", protocol("wrong-token-entirely")],
            ["idai.v1", "bearer.***"],
        ):
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect("/ws/v1/live", subprotocols=wrong):
                    pass
        # The subprotocol is for sockets only: it opens no REST route.
        headers = {"sec-websocket-protocol": protocol(TOKEN)}
        assert client.get("/api/v1/events", headers=headers).status_code == 401
