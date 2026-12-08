import pytest

from app.core.config import ServicesSettings
from app.safety import services
from app.safety.services import ServiceFinder, overpass_query, parse_elements

HERE = (23.7500, 90.3900)
ANSWER = {
    "elements": [
        {
            "type": "node",
            "lat": 23.7600,
            "lon": 90.3900,
            "tags": {"amenity": "hospital", "name": "Far Hospital"},
        },
        {
            "type": "way",
            "center": {"lat": 23.7510, "lon": 90.3900},
            "tags": {"amenity": "hospital", "name": "Near Hospital", "phone": "123"},
        },
        {"type": "node", "lat": 23.7520, "lon": 90.3900, "tags": {"amenity": "police"}},
        {"type": "node", "lat": 23.7501, "lon": 90.3900, "tags": {"amenity": "cafe"}},
        {"type": "way", "tags": {"amenity": "police"}},  # no position
    ]
}


def finder(tmp_path, fetch=None, **options):
    config = ServicesSettings(fallback_file=tmp_path / "list.yaml", **options)
    return ServiceFinder(config, tmp_path / "cache.json", fetch)


def test_nearest_services_with_coordinates(tmp_path):
    sent = []

    def fetch(url, query, timeout):
        sent.append(query)
        return ANSWER

    result = finder(tmp_path, fetch).find(*HERE)
    assert result.status == "ok"
    assert [(s.kind, s.name) for s in result.services] == [
        ("hospital", "Near Hospital"),
        ("hospital", "Far Hospital"),
        ("police", "Unnamed police"),
    ]
    near = result.services[0]
    assert (near.lat, near.lon, near.phone) == (23.7510, 90.3900, "123")
    assert 100 < near.distance_m < 125
    assert len(sent) == 1 and "23.75000,90.39000" in sent[0]


def test_search_widens_while_a_kind_is_missing(tmp_path):
    radii = []

    def fetch(url, query, timeout):
        radii.append("around:20000" in query)
        return {"elements": ANSWER["elements"][:1]}

    assert finder(tmp_path, fetch).find(*HERE).status == "ok"
    assert radii == [False, True]


def test_offline_uses_a_nearby_earlier_result(tmp_path):
    finder(tmp_path, lambda *_: ANSWER).find(*HERE)

    def offline(*_):
        raise OSError("no network")

    later = finder(tmp_path, offline)
    assert later.find(*HERE).status == "cached"
    assert later.find(24.9, 91.8).status == "unavailable"  # too far to reuse


def test_offline_falls_back_to_your_own_list(tmp_path):
    (tmp_path / "list.yaml").write_text(
        "- {kind: hospital, name: My Hospital, lat: 23.76, lon: 90.39}\n"
    )
    result = finder(tmp_path, provider="off").find(*HERE)
    assert (result.status, result.services[0].name) == ("fallback", "My Hospital")


def test_only_https_is_allowed():
    with pytest.raises(ValueError):
        ServicesSettings(url="http://example.test/api")


def test_the_request_names_nobody():
    assert services.USER_AGENT == "vehicle-safety-client/1.0"
    assert "IDAI" not in overpass_query(*HERE, 5000, 8)
    assert parse_elements({}) == []
