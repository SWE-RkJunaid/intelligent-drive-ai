"""Nearest hospitals and police stations from OpenStreetMap.

Only the query location is sent. If the lookup fails, an earlier result for a nearby
place is used, then the optional list you keep in config/emergency_services.yaml.
Map data is not a verified emergency channel: nobody listed here is contacted.
"""

import json
import logging
import math
import threading
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

import yaml

from app.core.clock import utc_ms
from app.core.config import ServicesSettings

log = logging.getLogger(__name__)

KINDS = ("hospital", "police")
USER_AGENT = "vehicle-safety-client/1.0"  # deliberately generic: it identifies nobody
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
CACHE_ENTRIES = 20
CACHE_REUSE_M = 5_000.0
EARTH_RADIUS_M = 6_371_000.0

Status = Literal["pending", "ok", "cached", "fallback", "unavailable", "off", "no_position"]
Fetch = Callable[[str, str, float], dict[str, Any]]


@dataclass(frozen=True)
class Service:
    kind: str
    name: str
    lat: float
    lon: float
    distance_m: int  # in a straight line, not by road
    phone: str | None = None


@dataclass(frozen=True)
class ServiceResult:
    status: Status
    services: tuple[Service, ...] = ()
    queried_at: int | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    half = (
        math.sin((phi2 - phi1) / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(half))


def overpass_query(lat: float, lon: float, radius_m: int, timeout_s: float) -> str:
    around = f"(around:{radius_m},{lat:.5f},{lon:.5f})"
    return (
        f"[out:json][timeout:{int(timeout_s)}];"
        f'(nwr["amenity"="hospital"]{around};nwr["amenity"="police"]{around};);'
        "out center tags;"
    )


def overpass_fetch(url: str, query: str, timeout_s: float) -> dict[str, Any]:
    if not url.startswith("https://"):
        raise ValueError("The Overpass address must use https")
    request = urllib.request.Request(
        url,
        data=urllib.parse.urlencode({"data": query}).encode(),
        headers={"User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(request, timeout=timeout_s) as response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("The map service answer is too large")
    return json.loads(body)


def parse_elements(answer: dict[str, Any]) -> list[dict[str, Any]]:
    places = []
    for element in answer.get("elements", []):
        tags = element.get("tags") or {}
        point = element if "lat" in element else element.get("center") or {}
        if tags.get("amenity") not in KINDS or "lat" not in point or "lon" not in point:
            continue
        places.append(
            {
                "kind": tags["amenity"],
                "name": tags.get("name:en") or tags.get("name") or f"Unnamed {tags['amenity']}",
                "lat": float(point["lat"]),
                "lon": float(point["lon"]),
                "phone": tags.get("phone") or tags.get("contact:phone"),
            }
        )
    return places


def nearest(
    places: list[dict[str, Any]], lat: float, lon: float, per_kind: int
) -> tuple[Service, ...]:
    ranked = sorted(
        (
            Service(
                kind=place["kind"],
                name=place["name"],
                lat=place["lat"],
                lon=place["lon"],
                distance_m=round(haversine_m(lat, lon, place["lat"], place["lon"])),
                phone=place.get("phone"),
            )
            for place in places
        ),
        key=lambda service: service.distance_m,
    )
    return tuple(s for kind in KINDS for s in [r for r in ranked if r.kind == kind][:per_kind])


class ServiceFinder:
    def __init__(
        self,
        config: ServicesSettings,
        cache_path: Path,
        fetch: Fetch | None = None,
    ) -> None:
        self._config = config
        self._cache_path = cache_path
        self._fetch = fetch
        self._lock = threading.Lock()

    def find(self, lat: float, lon: float) -> ServiceResult:
        config = self._config
        if config.provider == "off":
            return self._offline(lat, lon, "off", "The map lookup is switched off")
        try:
            places: list[dict[str, Any]] = []
            for radius in config.radius_m:  # widen only while a kind is still missing
                query = overpass_query(lat, lon, radius, config.timeout_s)
                fetch = self._fetch or overpass_fetch
                places = parse_elements(fetch(config.url, query, config.timeout_s))
                if {place["kind"] for place in places} >= set(KINDS):
                    break
            if not places:
                return self._offline(lat, lon, "unavailable", "Nothing found nearby")
        except Exception as error:
            log.warning("Nearby-services lookup failed: %s", error)
            return self._offline(lat, lon, "unavailable", str(error))
        self._save(lat, lon, places)
        return ServiceResult("ok", nearest(places, lat, lon, config.per_kind), utc_ms())

    def _offline(self, lat: float, lon: float, status: Status, error: str) -> ServiceResult:
        per_kind = self._config.per_kind
        close = [
            entry
            for entry in self._load()
            if haversine_m(lat, lon, entry["lat"], entry["lon"]) <= CACHE_REUSE_M
        ]
        if close:
            entry = max(close, key=lambda item: item["at"])
            services = nearest(entry["places"], lat, lon, per_kind)
            return ServiceResult("cached", services, entry["at"], error)
        try:
            listed = yaml.safe_load(self._config.fallback_file.read_text(encoding="utf-8")) or []
            services = nearest(listed, lat, lon, per_kind)
        except FileNotFoundError:
            services = ()
        except Exception:
            log.exception("Could not read %s", self._config.fallback_file)
            services = ()
        if services:
            return ServiceResult("fallback", services, None, error)
        return ServiceResult(status, (), None, error)

    def _load(self) -> list[dict[str, Any]]:
        try:
            return json.loads(self._cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _save(self, lat: float, lon: float, places: list[dict[str, Any]]) -> None:
        # Only the places around the point are kept, nearest first.
        kept = sorted(places, key=lambda p: haversine_m(lat, lon, p["lat"], p["lon"]))[:100]
        with self._lock:
            entries = self._load()
            entries.append({"lat": lat, "lon": lon, "at": utc_ms(), "places": kept})
            try:
                self._cache_path.parent.mkdir(parents=True, exist_ok=True)
                temporary = self._cache_path.with_suffix(".tmp")
                temporary.write_text(json.dumps(entries[-CACHE_ENTRIES:]), encoding="utf-8")
                temporary.replace(self._cache_path)
            except OSError:
                log.exception("Could not save the nearby-services cache")
