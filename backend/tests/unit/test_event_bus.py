from app.core.event_bus import EventBus


def test_delivers_only_to_the_topic():
    bus, seen = EventBus(), []
    bus.subscribe("alert", seen.append)
    bus.publish("alert", 1)
    bus.publish("other", 2)
    assert seen == [1]


def test_failing_handler_does_not_block_others():
    bus, seen = EventBus(), []
    bus.subscribe("alert", lambda _message: 1 / 0)
    bus.subscribe("alert", seen.append)
    bus.publish("alert", "x")
    assert seen == ["x"]


def test_unsubscribe_is_idempotent():
    bus, seen = EventBus(), []
    unsubscribe = bus.subscribe("alert", seen.append)
    unsubscribe()
    unsubscribe()
    bus.publish("alert", 1)
    assert seen == []
