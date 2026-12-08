"""Keeps the last seconds of both cameras in memory and saves them around an event.

Frames are held as JPEG. A clip is written on its own thread, so recording carries on.
Time with no camera frame is shown black rather than as a frozen picture, and anything
from a simulated or recorded source is labelled in the picture itself.
Clips stay on this device. The driver camera clip shows the driver's face.
"""

import hashlib
import logging
import queue
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from app.core.clock import monotonic
from app.core.config import BlackboxSettings
from app.hal.types import Sample
from app.storage.models import Event
from app.storage.repositories import ClipRepository

log = logging.getLogger(__name__)

CAMERAS = {"road_camera": "road", "driver_camera": "driver"}
MAX_WIDTH = 640
JPEG_QUALITY = 75
GAP_S = 1.0  # longer without a frame is a gap
MAX_PENDING = 4  # events being recorded at once
CODECS = ("avc1", "mp4v")  # H.264 plays in browsers; the other is a fallback


@dataclass(frozen=True)
class Stored:
    at: float
    jpeg: bytes


@dataclass
class Recording:
    event_id: str
    locked: bool
    triggered_at: float
    until: float
    frames: dict[str, list[Stored]] = field(default_factory=dict)


class Recorder:
    def __init__(
        self,
        config: BlackboxSettings,
        data_dir: Path,
        latest: Callable[[str], Sample | None],
        clips: ClipRepository,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._config = config
        self._data_dir = data_dir
        self._latest = latest
        self._clips = clips
        self._clock = clock
        self._lock = threading.Lock()
        self._ring: dict[str, deque[Stored]] = {name: deque() for name in CAMERAS}
        self._seen: dict[str, int] = {}
        self._pending: list[Recording] = []
        self._cooldown: dict[str, float] = {}
        self._jobs: queue.Queue[Recording | None] = queue.Queue()
        self._stop = threading.Event()
        self._capture_thread = threading.Thread(target=self._run, name="blackbox", daemon=True)
        self._writer_thread = threading.Thread(target=self._write_loop, name="clips", daemon=True)

    def start(self) -> None:
        self._capture_thread.start()
        self._writer_thread.start()

    def stop(self) -> None:
        """Save whatever is being recorded before shutting down."""
        self._stop.set()
        if self._capture_thread.is_alive():
            self._capture_thread.join(3.0)
        self.finish(now=float("inf"))
        if self._writer_thread.is_alive():
            self._jobs.put(None)
            self._writer_thread.join(30.0)

    def on_event(self, event: Event) -> None:
        """Crashes are always kept; critical warnings are kept until space is needed."""
        if event.type == "crash":
            self.trigger(event.id, locked=True)
        elif event.severity == "critical" and event.type in ("collision", "drowsiness"):
            now = self._clock()
            if now - self._cooldown.get(event.type, -1e9) >= self._config.cooldown_s:
                self._cooldown[event.type] = now
                self.trigger(event.id, locked=False)

    def trigger(self, event_id: str, *, locked: bool) -> bool:
        now = self._clock()
        with self._lock:
            if len(self._pending) >= MAX_PENDING:
                if not locked:
                    return False
                # A crash takes the place of the oldest unlocked recording, if any.
                spare = next((r for r in self._pending if not r.locked), None)
                if spare is not None:
                    self._pending.remove(spare)
            recording = Recording(event_id, locked, now, now + self._config.post_s)
            for camera, ring in self._ring.items():
                recording.frames[camera] = [f for f in ring if f.at >= now - self._config.pre_s]
            self._pending.append(recording)
        return True

    # --- capture ---------------------------------------------------------------

    def _run(self) -> None:
        period = 1.0 / self._config.fps
        due = monotonic()
        while not self._stop.is_set():
            try:
                now = self._clock()
                self.capture(now)
                self.finish(now)
            except Exception:
                log.exception("Blackbox capture failed")
                self._stop.wait(0.5)
            due = max(due + period, monotonic())
            self._stop.wait(due - monotonic())

    def capture(self, now: float) -> None:
        for camera, ring in self._ring.items():
            sample = self._latest(camera)
            if sample is None or sample.payload.frame_id == self._seen.get(camera):
                continue
            self._seen[camera] = sample.payload.frame_id
            jpeg = self._encode(sample)
            if jpeg is None:
                continue
            stored = Stored(sample.t_monotonic, jpeg)
            with self._lock:
                ring.append(stored)
                while ring and ring[0].at < now - self._config.pre_s:
                    ring.popleft()
                for recording in self._pending:
                    if recording.triggered_at < stored.at <= recording.until:
                        recording.frames[camera].append(stored)

    def _encode(self, sample: Sample) -> bytes | None:
        image = sample.payload.image
        height, width = image.shape[:2]
        if width > MAX_WIDTH:
            size = (MAX_WIDTH, round(height * MAX_WIDTH / width))
            image = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
        if sample.mode != "real":
            image = image.copy()
            label = "SIMULATED" if sample.mode == "simulated" else "RECORDING REPLAY"
            for colour, thickness in (((0, 0, 0), 3), ((0, 255, 255), 1)):
                cv2.putText(
                    image,
                    label,
                    (8, image.shape[0] - 10),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.5,
                    colour,
                    thickness,
                    cv2.LINE_AA,
                )
        ok, buffer = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        return buffer.tobytes() if ok else None

    def finish(self, now: float) -> None:
        with self._lock:
            done = [r for r in self._pending if now >= r.until]
            self._pending = [r for r in self._pending if now < r.until]
        for recording in done:
            self._jobs.put(recording)

    # --- writing ---------------------------------------------------------------

    def _write_loop(self) -> None:
        while (recording := self._jobs.get()) is not None:
            try:
                self.write(recording)
            except Exception:
                log.exception("Could not save the clip for event %s", recording.event_id)

    def write(self, recording: Recording) -> None:
        folder = self._data_dir / "clips" / recording.event_id
        for camera, frames in recording.frames.items():
            if not frames:
                continue
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{CAMERAS[camera]}.mp4"
            self._write_video(path, frames)
            self._clips.add(
                event_id=recording.event_id,
                camera=CAMERAS[camera],
                path=path.relative_to(self._data_dir).as_posix(),
                pre_s=round(max(0.0, recording.triggered_at - frames[0].at), 1),
                post_s=round(max(0.0, frames[-1].at - recording.triggered_at), 1),
                bytes=path.stat().st_size,
                sha256=_sha256(path),
                locked=recording.locked,
            )
        self.enforce_cap()

    def _write_video(self, path: Path, frames: list[Stored]) -> None:
        first = cv2.imdecode(np.frombuffer(frames[0].jpeg, np.uint8), cv2.IMREAD_COLOR)
        height, width = (value - value % 2 for value in first.shape[:2])  # H.264 needs even
        writer = None
        for codec in CODECS:
            writer = cv2.VideoWriter(
                str(path), cv2.VideoWriter_fourcc(*codec), self._config.fps, (width, height)
            )
            if writer.isOpened():
                break
            writer.release()
            writer = None
        if writer is None:
            raise RuntimeError("No video encoder is available")
        black = np.zeros((height, width, 3), np.uint8)
        try:
            # One output frame per tick of real time, so the clip plays at true speed.
            start, step = frames[0].at, 1.0 / self._config.fps
            index, image, decoded = 0, first, 0
            for tick in range(int((frames[-1].at - start) / step + 0.5) + 1):
                at = start + tick * step
                while index + 1 < len(frames) and frames[index + 1].at <= at + step / 2:
                    index += 1
                if index != decoded:
                    data = np.frombuffer(frames[index].jpeg, np.uint8)
                    image, decoded = cv2.imdecode(data, cv2.IMREAD_COLOR), index
                if at - frames[index].at > GAP_S:
                    writer.write(black)
                elif image.shape[:2] == (height, width):
                    writer.write(image)
                else:
                    writer.write(cv2.resize(image, (width, height)))
        finally:
            writer.release()

    def enforce_cap(self) -> None:
        """Delete the oldest unlocked clips until under the cap. Locked ones are kept."""
        cap = self._config.max_gb * 1024**3
        total = self._clips.total_bytes()
        for clip in self._clips.unlocked_oldest_first():
            if total <= cap:
                return
            path = self._data_dir / clip.path
            path.unlink(missing_ok=True)
            if path.parent.is_dir() and not any(path.parent.iterdir()):
                path.parent.rmdir()
            self._clips.delete(clip.id)
            total -= clip.bytes or 0
        if total > cap:
            log.warning("Locked clips alone exceed the blackbox limit; none were deleted")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
