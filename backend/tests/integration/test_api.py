import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import create_app
from app.storage.database import Database
from app.storage.models import Trip
from tests.conftest import LOCAL

TOKEN = "test-token-0123456789"


def test_health(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0"}


def test_status_does_not_claim_unbuilt_features(client):
    body = client.get("/api/v1/system/status").json()
    assert body["simulation"] is True
    assert body["database_revision"] == "0001"
    assert body["components"]["database"]["state"] == "ok"
    assert body["components"]["sensors"]["detail"].endswith("7 not real")
    assert body["components"]["vision"]["state"] in ("ok", "degraded")


def test_events_list_filter_page_and_get(client):
    events = client.app.state.events
    for at, kind in ((1000, "hazard"), (2000, "crash"), (3000, "hazard")):
        events.add(
            type=kind, severity="warning", is_simulated=True, occurred_at=at, details={"n": at}
        )

    first = client.get("/api/v1/events", params={"limit": 2}).json()
    assert [item["occurred_at"] for item in first["items"]] == [3000, 2000]
    second = client.get(
        "/api/v1/events", params={"limit": 2, "cursor": first["next_cursor"]}
    ).json()
    assert [item["occurred_at"] for item in second["items"]] == [1000]
    assert second["next_cursor"] is None

    hazards = client.get("/api/v1/events", params={"type": "hazard"}).json()["items"]
    assert len(hazards) == 2
    one = client.get(f"/api/v1/events/{hazards[0]['id']}").json()
    assert one["details"] == {"n": 3000}


@pytest.mark.parametrize(
    "url, status, code",
    [
        ("/api/v1/events/nope", 404, "not_found"),
        ("/api/v1/events?limit=0", 422, "invalid_request"),
        ("/api/v1/events?type=bogus", 422, "invalid_request"),
        ("/api/v1/events?cursor=abc", 422, "error"),
        ("/api/v1/nothing", 404, "not_found"),
    ],
)
def test_errors_share_one_shape(client, url, status, code):
    response = client.get(url)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code


def test_remote_client_is_refused_without_token(settings):
    with TestClient(
        create_app(settings), base_url="http://127.0.0.1", client=("192.168.1.20", 5000)
    ) as remote:
        assert remote.get("/api/v1/health").status_code == 403


def test_foreign_host_name_is_refused_without_token(client):
    response = client.get("/api/v1/system/status", headers={"host": "attacker.example"})
    assert response.status_code == 403


def test_websocket_is_guarded(client):
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect("/ws/v1/live", headers={"host": "attacker.example"}):
            pass
    assert refused.value.code == 1008


def test_token_protects_everything_but_health(make_settings):
    app = create_app(make_settings(IDAI_HOST="0.0.0.0", IDAI_API_TOKEN=TOKEN))
    with TestClient(app, base_url="http://car.local", client=("192.168.1.20", 5000)) as remote:
        assert remote.get("/api/v1/health").status_code == 200
        assert remote.get("/api/v1/events").status_code == 401
        assert remote.get("/docs").status_code == 401
        wrong = {"authorization": "Bearer wrong"}
        assert remote.get("/api/v1/events", headers=wrong).status_code == 401
        right = {"authorization": f"Bearer {TOKEN}"}
        assert remote.get("/api/v1/events", headers=right).status_code == 200


def test_trip_is_closed_on_shutdown(settings):
    with TestClient(create_app(settings), **LOCAL) as running:
        trip_id = running.app.state.trip_id
    database = Database(settings.database_path)
    with database.session() as session:
        assert session.get(Trip, trip_id).ended_at is not None
    database.close()
