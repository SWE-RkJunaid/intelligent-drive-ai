"""Database tables. Types are portable between SQLite and PostgreSQL.

Times are UTC epoch milliseconds. JSON is stored as text. Keys are UUID strings.
"""

from sqlalchemy import (
    BigInteger,
    Double,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Text,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)
    # SQLAlchemy 2.0 and 2.1 disagree on the default; coordinates need double precision.
    type_annotation_map = {float: Double}


def _uuid_key() -> Mapped[str]:
    return mapped_column(String(36), primary_key=True)


class Trip(Base):
    __tablename__ = "trips"

    id: Mapped[str] = _uuid_key()
    vehicle_id: Mapped[str] = mapped_column(Text)
    profile: Mapped[str] = mapped_column(Text)
    started_at: Mapped[int] = mapped_column(BigInteger)
    ended_at: Mapped[int | None] = mapped_column(BigInteger)


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (Index("ix_events_time", "occurred_at"),)

    id: Mapped[str] = _uuid_key()
    trip_id: Mapped[str | None] = mapped_column(ForeignKey("trips.id"))
    type: Mapped[str] = mapped_column(String(20))
    severity: Mapped[str] = mapped_column(String(10))
    occurred_at: Mapped[int] = mapped_column(BigInteger)
    lat: Mapped[float | None]
    lon: Mapped[float | None]
    is_simulated: Mapped[bool]
    details_json: Mapped[str | None] = mapped_column(Text)


class Telemetry(Base):
    __tablename__ = "telemetry"
    __table_args__ = (Index("ix_telemetry_trip", "trip_id", "recorded_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trip_id: Mapped[str | None] = mapped_column(ForeignKey("trips.id"))
    recorded_at: Mapped[int] = mapped_column(BigInteger)
    lat: Mapped[float | None]
    lon: Mapped[float | None]
    speed_kmh: Mapped[float | None]
    accel_g: Mapped[float | None]
    fps: Mapped[float | None]
    min_ttc_s: Mapped[float | None]
    is_simulated: Mapped[bool]


class Clip(Base):
    __tablename__ = "clips"

    id: Mapped[str] = _uuid_key()
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id"))
    camera: Mapped[str] = mapped_column(String(10))
    path: Mapped[str] = mapped_column(Text)
    pre_s: Mapped[float | None]
    post_s: Mapped[float | None]
    bytes: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64))
    locked: Mapped[bool] = mapped_column(server_default=text("0"))
    created_at: Mapped[int] = mapped_column(BigInteger)


class Hazard(Base):
    __tablename__ = "hazards"
    __table_args__ = (Index("ix_hazards_geo", "lat", "lon"),)

    id: Mapped[str] = _uuid_key()
    type: Mapped[str] = mapped_column(String(20))
    lat: Mapped[float]
    lon: Mapped[float]
    confidence: Mapped[float | None]
    source: Mapped[str] = mapped_column(String(20))
    sightings: Mapped[int] = mapped_column(server_default=text("1"))
    first_seen: Mapped[int] = mapped_column(BigInteger)
    last_seen: Mapped[int] = mapped_column(BigInteger)
    is_simulated: Mapped[bool]
    sync_state: Mapped[str] = mapped_column(String(10), server_default=text("'pending'"))


class SosIncident(Base):
    __tablename__ = "sos_incidents"

    id: Mapped[str] = _uuid_key()
    event_id: Mapped[str | None] = mapped_column(ForeignKey("events.id"))
    state: Mapped[str] = mapped_column(String(20))
    severity: Mapped[str] = mapped_column(String(10))
    countdown_ends_at: Mapped[int | None] = mapped_column(BigInteger)
    cancelled_at: Mapped[int | None] = mapped_column(BigInteger)
    payload_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    services_json: Mapped[str | None] = mapped_column(Text)
    is_simulated: Mapped[bool]
    created_at: Mapped[int] = mapped_column(BigInteger)


class SosDispatch(Base):
    __tablename__ = "sos_dispatches"

    id: Mapped[str] = _uuid_key()
    incident_id: Mapped[str] = mapped_column(ForeignKey("sos_incidents.id"))
    channel: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    attempts: Mapped[int]
    last_error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[int] = mapped_column(BigInteger)


class VehicleProfile(Base):
    __tablename__ = "vehicle_profile"

    vehicle_id: Mapped[str] = mapped_column(Text, primary_key=True)
    plate: Mapped[str | None] = mapped_column(Text)
    medical_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    contacts_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    updated_at: Mapped[int] = mapped_column(BigInteger)
