"""Runs the detector on the newest road frame in its own thread.

Frames that arrive while a detection is running are skipped, never queued.
"""

import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

from app.core.clock import monotonic
from app.core.event_bus import EventBus
from app.hal.types import CameraFrame, Mode, Sample
from app.vision.detectors import Detector
from app.vision.tracker import Tracker
from app.vision.types import Track

log = logging.getLogger(__name__)

DETECTIONS_TOPIC = "detections"
VISION_STATE_TOPIC = "vision.state"
FRAME_STALE_S = 1.0
RESULT_STALE_S = 2.0
MAX_CONSECUTIVE_ERRORS = 5
LOW_CONF = 0.25  # the floor built into the ONNX export

State = Literal["loading", "ok", "degraded", "offline"]


@dataclass(frozen=True)
class VisionResult:
    frame: CameraFrame
    mode: Mode
    t_monotonic: float  # when the frame was captured
    tracks: tuple[Track, ...]
    inference_ms: float


@dataclass(frozen=True)
class VisionStatus:
    state: State
    detail: str
    backend: str | None
    provider: str | None
    fps: float
    inference_ms: float | None


class VisionPipeline:
    def __init__(
        self,
        load_detector: Callable[[], Detector],
        latest_frame: Callable[[], Sample | None],
        bus: EventBus,
        *,
        conf: float,
        roi: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
        max_box_width: float = 1.0,
    ) -> None:
        self._load = load_detector
        self._latest_frame = latest_frame
        self._bus = bus
        self._conf = conf
        self._roi = roi
        self._max_box_width = max_box_width
        self._tracker = Tracker(conf)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="vision", daemon=True)
        self._detector: Detector | None = None
        self._result: VisionResult | None = None
        self._finished: deque[float] = deque(maxlen=30)
        self._error: str | None = None
        self._errors = 0

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(5.0)

    def _run(self) -> None:
        try:
            detector = self._load()
        except Exception as error:
            log.error("Vision is offline: %s", error)
            with self._lock:
                self._error = str(error)
            self._bus.publish(VISION_STATE_TOPIC, str(error))
            return
        with self._lock:
            self._detector = detector
        log.info("Vision ready: %s on %s", detector.backend, detector.provider)

        last_id = None
        while not self._stop.is_set():
            sample = self._latest_frame()
            if (
                sample is None
                or sample.payload.frame_id == last_id
                or monotonic() - sample.t_monotonic > FRAME_STALE_S
            ):
                self._stop.wait(0.005)
                continue
            last_id = sample.payload.frame_id
            self.process(detector, sample)

    def process(self, detector: Detector, sample: Sample) -> None:
        started = monotonic()
        try:
            detections = self._detect(detector, sample.payload.image)
            tracks = self._tracker.update(detections, sample.t_monotonic)
        except Exception as error:
            log.exception("Detection failed")
            with self._lock:
                self._errors += 1
                self._error = str(error)
                failed = self._errors == MAX_CONSECUTIVE_ERRORS
            if failed:
                self._bus.publish(VISION_STATE_TOPIC, str(error))
            self._stop.wait(0.1)
            return
        finished = monotonic()
        result = VisionResult(
            sample.payload,
            sample.mode,
            sample.t_monotonic,
            tuple(tracks),
            round((finished - started) * 1000, 1),
        )
        with self._lock:
            self._result = result
            self._finished.append(finished)
            self._errors = 0
            self._error = None
        self._bus.publish(DETECTIONS_TOPIC, result)

    def _detect(self, detector: Detector, image) -> list:
        """Search the road area only, and report boxes in whole-frame pixels."""
        height, width = image.shape[:2]
        left, top, right, bottom = self._roi
        x0, y0 = round(left * width), round(top * height)
        x1, y1 = round(right * width), round(bottom * height)
        found = detector.detect(image[y0:y1, x0:x1], min(LOW_CONF, self._conf))
        if self._max_box_width < 1.0:
            widest = self._max_box_width * (x1 - x0)
            found = [d for d in found if d.xyxy[2] - d.xyxy[0] <= widest]
        if not (x0 or y0):
            return found
        return [
            replace(d, xyxy=(d.xyxy[0] + x0, d.xyxy[1] + y0, d.xyxy[2] + x0, d.xyxy[3] + y0))
            for d in found
        ]

    def latest(self) -> VisionResult | None:
        """The newest result, or None if it is too old to act on."""
        with self._lock:
            result, errors = self._result, self._errors
        if result is None or errors or monotonic() - result.t_monotonic > RESULT_STALE_S:
            return None
        return result

    def status(self) -> VisionStatus:
        fresh = self.latest()
        with self._lock:
            detector, error, errors = self._detector, self._error, self._errors
            finished = list(self._finished)
        if detector is None:
            state: State = "offline" if error else "loading"
            detail = error or "Loading model"
        elif errors >= MAX_CONSECUTIVE_ERRORS:
            state, detail = "offline", error or "Detection keeps failing"
        elif fresh is None:
            state, detail = "degraded", error or "No recent camera frame"
        else:
            state, detail = "ok", f"{fresh.mode} road camera"
        span = finished[-1] - finished[0] if len(finished) > 1 else 0.0
        return VisionStatus(
            state=state,
            detail=detail,
            backend=detector.backend if detector else None,
            provider=detector.provider if detector else None,
            fps=round((len(finished) - 1) / span, 1) if span > 0 and fresh else 0.0,
            inference_ms=fresh.inference_ms if fresh else None,
        )
