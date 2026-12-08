from fastapi import APIRouter, HTTPException, Query, Request

from app.api.schemas import EventOut, EventPage, EventType, Severity

router = APIRouter(prefix="/events", tags=["events"])


def _parse_cursor(cursor: str) -> tuple[int, str]:
    at, separator, event_id = cursor.partition(":")
    if not (separator and event_id and at.isascii() and at.isdigit() and len(at) <= 15):
        raise HTTPException(422, "Invalid cursor")
    return int(at), event_id


@router.get("", response_model=EventPage)
def list_events(
    request: Request,
    type: EventType | None = None,
    severity: Severity | None = None,
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> EventPage:
    records = request.app.state.events.list(
        type=type,
        severity=severity,
        before=_parse_cursor(cursor) if cursor else None,
        limit=limit + 1,  # one extra row shows whether another page exists
    )
    page = records[:limit]
    more = len(records) > limit
    return EventPage(
        items=[EventOut.from_record(record) for record in page],
        next_cursor=f"{page[-1].occurred_at}:{page[-1].id}" if more else None,
    )


@router.get("/{event_id}", response_model=EventOut)
def get_event(request: Request, event_id: str) -> EventOut:
    record = request.app.state.events.get(event_id)
    if record is None:
        raise HTTPException(404, "Event not found")
    return EventOut.from_record(record)
