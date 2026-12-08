import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy.exc import IntegrityError

from app.storage.models import Base, Trip
from app.storage.repositories import EventRepository, TripRepository


def test_migration_matches_models(database):
    with database.engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    assert differences == []


def test_migrating_twice_is_safe(database):
    database.migrate()
    assert database.revision() == "0001"


def test_foreign_keys_are_enforced(database):
    with pytest.raises(IntegrityError):
        EventRepository(database).add(
            type="system", severity="info", is_simulated=True, trip_id="missing"
        )


def test_trip_start_and_end(database):
    trips = TripRepository(database)
    trip = trips.start("V1", "mac-sim")
    trips.end(trip.id)
    with database.session() as session:
        stored = session.get(Trip, trip.id)
    assert stored.ended_at >= stored.started_at


def test_paging_is_stable_when_timestamps_tie(database):
    events = EventRepository(database)
    ids = {
        events.add(type="system", severity="info", is_simulated=True, occurred_at=1000).id
        for _ in range(5)
    }
    seen, before = [], None
    while page := events.list(before=before, limit=2):
        seen += [record.id for record in page]
        before = (page[-1].occurred_at, page[-1].id)
    assert len(seen) == 5 and set(seen) == ids
