"""Record and announce sensors that go offline or come back."""

from app.core.event_bus import EventBus
from app.hal.manager import SENSOR_STATE_TOPIC, SensorStatus
from app.hal.types import Alert, HealthState
from app.safety import alerts
from app.safety.alerts import AlertArbiter
from app.storage.repositories import EventRepository


def watch_sensor_state(
    bus: EventBus, events: EventRepository, arbiter: AlertArbiter, trip_id: str
) -> None:
    offline: set[str] = set()

    def on_change(change: tuple[HealthState | None, SensorStatus]) -> None:
        _previous, status = change
        name = status.info.id
        if status.state == "offline" and name not in offline:
            offline.add(name)
            level, message = "warning", f"{name} is offline"
        elif status.state == "ok" and name in offline:
            offline.discard(name)
            level, message = "info", f"{name} recovered"
        else:
            return
        simulated = status.info.mode != "real"
        # Announce first, so a database fault cannot silence the warning.
        arbiter.notify(
            Alert(level, "sensor", message, simulated),
            alerts.SYSTEM,
            "sensor_offline" if level == "warning" else None,
        )
        events.add(
            type="sensor",
            severity=level,
            is_simulated=simulated,
            trip_id=trip_id,
            details={"sensor": name, "message": message, "error": status.error},
        )

    bus.subscribe(SENSOR_STATE_TOPIC, on_change)
