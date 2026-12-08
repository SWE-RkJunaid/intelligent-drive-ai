"""Thread-safe in-process publish/subscribe used between modules."""

import logging
import threading
from collections import defaultdict
from collections.abc import Callable
from typing import Any

Handler = Callable[[Any], None]
log = logging.getLogger(__name__)


class EventBus:
    """Handlers run on the publisher's thread, so they must return quickly."""

    def __init__(self) -> None:
        self._handlers: defaultdict[str, list[Handler]] = defaultdict(list)
        self._lock = threading.Lock()

    def subscribe(self, topic: str, handler: Handler) -> Callable[[], None]:
        with self._lock:
            self._handlers[topic].append(handler)

        def unsubscribe() -> None:
            with self._lock:
                if handler in self._handlers[topic]:
                    self._handlers[topic].remove(handler)

        return unsubscribe

    def publish(self, topic: str, message: Any) -> None:
        with self._lock:
            handlers = list(self._handlers.get(topic, ()))
        for handler in handlers:
            try:
                handler(message)
            except Exception:
                # One faulty subscriber must not stop the others (e.g. alerts).
                log.exception("Handler failed for topic '%s'", topic)
