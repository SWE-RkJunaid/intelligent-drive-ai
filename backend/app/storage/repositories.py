"""All queries live here so that other modules never build SQL."""

import json
import math
import threading
import uuid
from typing import Any

from sqlalchemy import and_, delete, func, or_, select

from app.core.clock import utc_ms
from app.storage.database import Database
from app.storage.models import (
    Clip,
    Event,
    Hazard,
    SosDispatch,
    SosIncident,
    Telemetry,
    Trip,
)

METRES_PER_DEGREE = 111_320.0


class TripRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def start(self, vehicle_id: str, profile: str) -> Trip:
        trip = Trip(
            id=str(uuid.uuid4()), vehicle_id=vehicle_id, profile=profile, started_at=utc_ms()
        )
        with self._db.session() as session:
            session.add(trip)
        return trip

    def end(self, trip_id: str) -> None:
        with self._db.session() as session:
            trip = session.get(Trip, trip_id)
            if trip is not None and trip.ended_at is None:
                trip.ended_at = utc_ms()


class EventRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def add(
        self,
        *,
        type: str,
        severity: str,
        is_simulated: bool,
        trip_id: str | None = None,
        occurred_at: int | None = None,
        lat: float | None = None,
        lon: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> Event:
        record = Event(
            id=str(uuid.uuid4()),
            trip_id=trip_id,
            type=type,
            severity=severity,
            occurred_at=utc_ms() if occurred_at is None else occurred_at,
            lat=lat,
            lon=lon,
            is_simulated=is_simulated,
            details_json=None if details is None else json.dumps(details),
        )
        with self._db.session() as session:
            session.add(record)
        return record

    def update(
        self, event_id: str, *, severity: str, is_simulated: bool, details: dict[str, Any]
    ) -> None:
        with self._db.session() as session:
            record = session.get(Event, event_id)
            if record is not None:
                record.severity = severity
                record.is_simulated = is_simulated
                record.details_json = json.dumps(details)

    def get(self, event_id: str) -> Event | None:
        with self._db.session() as session:
            return session.get(Event, event_id)

    def list(
        self,
        *,
        type: str | None = None,
        severity: str | None = None,
        before: tuple[int, str] | None = None,
        limit: int = 50,
    ) -> list[Event]:
        """Newest first. ``before`` is the (occurred_at, id) of the last row already seen."""
        query = select(Event).order_by(Event.occurred_at.desc(), Event.id.desc()).limit(limit)
        if type:
            query = query.where(Event.type == type)
        if severity:
            query = query.where(Event.severity == severity)
        if before:
            at, event_id = before
            query = query.where(
                or_(Event.occurred_at < at, and_(Event.occurred_at == at, Event.id < event_id))
            )
        with self._db.session() as session:
            return list(session.scalars(query))


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Flat-earth approximation, adequate over tens of metres."""
    north = (lat2 - lat1) * METRES_PER_DEGREE
    east = (lon2 - lon1) * METRES_PER_DEGREE * math.cos(math.radians(lat1))
    return math.hypot(north, east)


class HazardRepository:
    def __init__(self, database: Database) -> None:
        self._db = database
        self._lock = threading.Lock()  # find-then-insert must not run twice at once

    def upsert(
        self,
        *,
        type: str,
        lat: float,
        lon: float,
        confidence: float,
        source: str,
        is_simulated: bool,
        merge_radius_m: float,
    ) -> Hazard:
        """Count a repeat sighting nearby; simulated and real reports never merge."""
        now = utc_ms()
        margin = merge_radius_m / METRES_PER_DEGREE
        query = select(Hazard).where(
            Hazard.type == type,
            Hazard.is_simulated == is_simulated,
            Hazard.lat.between(lat - margin, lat + margin),
        )
        with self._lock, self._db.session() as session:
            for hazard in session.scalars(query):
                if distance_m(hazard.lat, hazard.lon, lat, lon) <= merge_radius_m:
                    hazard.sightings += 1
                    hazard.last_seen = now
                    hazard.confidence = max(hazard.confidence or 0.0, confidence)
                    hazard.sync_state = "pending"
                    return hazard
            hazard = Hazard(
                id=str(uuid.uuid4()),
                type=type,
                lat=lat,
                lon=lon,
                confidence=confidence,
                source=source,
                sightings=1,
                first_seen=now,
                last_seen=now,
                is_simulated=is_simulated,
                sync_state="pending",
            )
            session.add(hazard)
            return hazard

    def list(self, bbox: tuple[float, float, float, float], limit: int = 200) -> list[Hazard]:
        min_lat, min_lon, max_lat, max_lon = bbox
        query = (
            select(Hazard)
            .where(
                Hazard.lat.between(min_lat, max_lat),
                Hazard.lon.between(min_lon, max_lon),
            )
            .order_by(Hazard.last_seen.desc())
            .limit(limit)
        )
        with self._db.session() as session:
            return list(session.scalars(query))


OPEN_SOS_STATES = ("countdown", "dispatching", "queued")


class SosRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def create(self, **fields: Any) -> None:
        with self._db.session() as session:
            session.add(SosIncident(**fields))

    def update(self, incident_id: str, **fields: Any) -> None:
        with self._db.session() as session:
            record = session.get(SosIncident, incident_id)
            if record is not None:
                for name, value in fields.items():
                    setattr(record, name, value)

    def get(self, incident_id: str) -> SosIncident | None:
        with self._db.session() as session:
            return session.get(SosIncident, incident_id)

    def recent(self, limit: int = 50) -> list[SosIncident]:
        query = select(SosIncident).order_by(SosIncident.created_at.desc()).limit(limit)
        with self._db.session() as session:
            return list(session.scalars(query))

    def dispatches(self, incident_id: str) -> list[SosDispatch]:
        query = select(SosDispatch).where(SosDispatch.incident_id == incident_id)
        with self._db.session() as session:
            return list(session.scalars(query))

    def record_dispatch(self, incident_id: str, dispatch_id: str | None, **fields: Any) -> str:
        """One row per incident and channel, updated on every retry."""
        with self._db.session() as session:
            record = session.get(SosDispatch, dispatch_id) if dispatch_id else None
            if record is None:
                record = SosDispatch(id=str(uuid.uuid4()), incident_id=incident_id)
                session.add(record)
            for name, value in fields.items():
                setattr(record, name, value)
            record.updated_at = utc_ms()
            return record.id

    def interrupt_open(self) -> list[str]:
        """Mark incidents left unfinished by a previous run."""
        query = select(SosIncident).where(SosIncident.state.in_(OPEN_SOS_STATES))
        with self._db.session() as session:
            records = list(session.scalars(query))
            for record in records:
                record.state = "interrupted"
            return [record.id for record in records]


class ClipRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def add(self, **fields: Any) -> str:
        clip_id = str(uuid.uuid4())
        with self._db.session() as session:
            session.add(Clip(id=clip_id, created_at=utc_ms(), **fields))
        return clip_id

    def get(self, clip_id: str) -> Clip | None:
        with self._db.session() as session:
            return session.get(Clip, clip_id)

    def find(self, event_id: str | None = None, limit: int = 100) -> list[Clip]:
        query = select(Clip).order_by(Clip.created_at.desc(), Clip.camera.desc()).limit(limit)
        if event_id:
            query = query.where(Clip.event_id == event_id)
        with self._db.session() as session:
            return list(session.scalars(query))

    def total_bytes(self) -> int:
        with self._db.session() as session:
            return session.scalar(select(func.coalesce(func.sum(Clip.bytes), 0)))

    def unlocked_oldest_first(self) -> list[Clip]:
        query = select(Clip).where(Clip.locked.is_(False)).order_by(Clip.created_at)
        with self._db.session() as session:
            return list(session.scalars(query))

    def delete(self, clip_id: str) -> None:
        with self._db.session() as session:
            session.execute(delete(Clip).where(Clip.id == clip_id))


class TelemetryRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def add(self, **fields: Any) -> None:
        with self._db.session() as session:
            session.add(Telemetry(**fields))

    def between(
        self, since: int | None = None, until: int | None = None, limit: int = 600
    ) -> list[Telemetry]:
        """The newest rows in the range, returned oldest first."""
        query = select(Telemetry).order_by(Telemetry.recorded_at.desc()).limit(limit)
        if since is not None:
            query = query.where(Telemetry.recorded_at >= since)
        if until is not None:
            query = query.where(Telemetry.recorded_at <= until)
        with self._db.session() as session:
            return list(session.scalars(query))[::-1]

    def prune(self, before: int) -> None:
        with self._db.session() as session:
            session.execute(delete(Telemetry).where(Telemetry.recorded_at < before))
