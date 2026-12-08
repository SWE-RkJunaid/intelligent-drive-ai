"""A small tracker in the style of ByteTrack.

Confident detections are matched first and may start tracks. Weaker ones can only
continue an existing track. Each box is predicted with a constant-velocity filter.
Only boxes seen in the current frame are reported; none are invented.
"""

import itertools
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from app.vision.types import Detection, Track

Box = tuple[float, float, float, float]
# Older class votes fade, so a wrong or outdated label is corrected within a few frames.
VOTE_DECAY = 0.7


def iou(a: Box, b: Box) -> float:
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    overlap = width * height
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - overlap
    return overlap / union


@dataclass
class _State:
    id: int
    box: Box
    seen_at: float
    conf: float
    hits: int = 1
    velocity: np.ndarray = field(default_factory=lambda: np.zeros(4))
    votes: defaultdict = field(default_factory=lambda: defaultdict(float))

    def predicted(self, now: float) -> Box:
        return tuple(np.asarray(self.box) + self.velocity * (now - self.seen_at))

    def update(self, detection: Detection, now: float) -> None:
        # Alpha-beta filter on the box corners.
        elapsed = now - self.seen_at
        predicted = np.asarray(self.predicted(now))
        residual = np.asarray(detection.xyxy) - predicted
        self.box = tuple(float(v) for v in predicted + 0.6 * residual)
        if elapsed > 0:
            self.velocity = self.velocity + 0.2 * residual / elapsed
        self.seen_at = now
        self.conf = detection.conf
        self.hits += 1
        for key in self.votes:
            self.votes[key] *= VOTE_DECAY
        self.votes[(detection.class_id, detection.name)] += detection.conf


class Tracker:
    def __init__(
        self,
        high_conf: float,
        *,
        match_iou: float = 0.3,
        max_lost_s: float = 1.0,
        confirm_hits: int = 2,
    ) -> None:
        self._high = high_conf
        self._match_iou = match_iou
        self._max_lost = max_lost_s
        self._confirm = confirm_hits
        self._tracks: list[_State] = []
        self._ids = itertools.count(1)

    def reset(self) -> None:
        self._tracks.clear()

    def update(self, detections: list[Detection], now: float) -> list[Track]:
        self._tracks = [t for t in self._tracks if now - t.seen_at <= self._max_lost]
        strong = [d for d in detections if d.conf >= self._high]
        weak = [d for d in detections if d.conf < self._high]

        matched: list[_State] = []
        free = list(self._tracks)
        unmatched_strong = self._match(strong, free, matched, now)
        self._match(weak, free, matched, now)

        for detection in unmatched_strong:
            state = _State(next(self._ids), detection.xyxy, now, detection.conf)
            state.votes[(detection.class_id, detection.name)] += detection.conf
            self._tracks.append(state)
            matched.append(state)

        reported = []
        for state in matched:
            if state.hits >= self._confirm:
                class_id, name = max(state.votes, key=state.votes.get)
                reported.append(Track(state.id, class_id, name, state.conf, state.box))
        return sorted(reported, key=lambda track: track.id)

    def _match(
        self,
        detections: list[Detection],
        free: list[_State],
        matched: list[_State],
        now: float,
    ) -> list[Detection]:
        """Greedy best-overlap first. Removes used tracks from free."""
        pairs = sorted(
            (
                (iou(state.predicted(now), detection.xyxy), d_index, state.id, state)
                for d_index, detection in enumerate(detections)
                for state in free
            ),
            reverse=True,
            key=lambda pair: pair[0],
        )
        used: set[int] = set()
        for overlap, d_index, _track_id, state in pairs:
            if overlap < self._match_iou:
                break
            if d_index in used or state not in free:
                continue
            state.update(detections[d_index], now)
            used.add(d_index)
            free.remove(state)
            matched.append(state)
        return [d for index, d in enumerate(detections) if index not in used]
