from app.adas.collision import Assessment, CollisionState
from app.adas.service import AdasService
from app.safety.alerts import AlertArbiter


def test_each_new_escalation_is_recorded_once():
    service = AdasService.__new__(AdasService)
    service._arbiter, service._recorded_stage = AlertArbiter({}), 0
    recorded = []
    service._record = lambda kind, severity, *_: recorded.append(severity)
    threat = Assessment("c1", 1, "CAR", 5.0, 5.0, 1.0, True, "camera", False)
    for stage in ("critical", "critical", "warning", "critical", "caution", "critical"):
        service._announce_collision(CollisionState(stage, threat=threat))
    # Dropping only to "warning" is the same episode; dropping below it ends the episode.
    assert recorded == ["critical", "critical"]
