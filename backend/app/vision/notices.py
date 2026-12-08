"""Announce and record that the primary detector is not working."""

from app.core.event_bus import EventBus
from app.hal.types import Alert
from app.safety import alerts
from app.safety.alerts import AlertArbiter
from app.storage.repositories import EventRepository
from app.vision.pipeline import VISION_STATE_TOPIC


def watch_vision_state(
    bus: EventBus,
    events: EventRepository,
    arbiter: AlertArbiter,
    trip_id: str,
    is_simulated: bool,
) -> None:
    def on_failure(error: str) -> None:
        message = "Vehicle detection is offline"
        arbiter.notify(
            Alert("warning", "system", message, is_simulated), alerts.SYSTEM, "vision_offline"
        )
        events.add(
            type="system",
            severity="warning",
            is_simulated=is_simulated,
            trip_id=trip_id,
            details={"message": message, "error": error},
        )

    bus.subscribe(VISION_STATE_TOPIC, on_failure)
