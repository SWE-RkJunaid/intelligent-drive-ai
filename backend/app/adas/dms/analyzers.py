"""Where face measurements come from: MediaPipe for camera images, or the simulator."""

import math
from pathlib import Path
from typing import Protocol

import numpy as np

from app.adas.dms.monitor import FaceObservation
from app.hal.simulated.world import ScenarioPlayer
from app.hal.types import Sample
from app.vision.detectors import verify_checksum

# Face-mesh landmark numbers: two corners, then pairs of upper and lower lid points.
RIGHT_EYE = (33, 133, (160, 144), (158, 153))
LEFT_EYE = (362, 263, (385, 380), (387, 373))
MOUTH = (78, 308, (13, 14))


class FaceAnalyzer(Protocol):
    source: str

    def analyze(self, sample: Sample) -> FaceObservation | None: ...

    def close(self) -> None: ...


def aspect_ratio(points: np.ndarray, shape: tuple) -> float:
    """Mean vertical opening divided by the corner-to-corner width."""
    first, second, *pairs = shape
    width = np.linalg.norm(points[first] - points[second])
    if width == 0:
        return 0.0
    opening = np.mean([np.linalg.norm(points[a] - points[b]) for a, b in pairs])
    return float(opening / width)


def pitch_from_matrix(matrix: np.ndarray) -> float:
    """Head pitch in degrees from MediaPipe's face transform; positive is nose down."""
    return math.degrees(math.atan2(matrix[2][1], matrix[2][2]))


class MediaPipeAnalyzer:
    source = "mediapipe"

    def __init__(self, model: Path) -> None:
        verify_checksum(model)
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision

        self._mp = mp
        self._landmarker = vision.FaceLandmarker.create_from_options(
            vision.FaceLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(model)),
                running_mode=vision.RunningMode.VIDEO,
                num_faces=1,
                output_facial_transformation_matrixes=True,
            )
        )
        self._last_ms = 0

    def analyze(self, sample: Sample) -> FaceObservation | None:
        frame = sample.payload
        rgb = np.ascontiguousarray(frame.image[:, :, ::-1])
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        self._last_ms = max(self._last_ms + 1, int(sample.t_monotonic * 1000))
        result = self._landmarker.detect_for_video(image, self._last_ms)
        if not result.face_landmarks:
            return None
        size = (frame.width, frame.height)
        points = np.array([(p.x, p.y) for p in result.face_landmarks[0]]) * size
        matrices = result.facial_transformation_matrixes
        return FaceObservation(
            ear=(aspect_ratio(points, RIGHT_EYE) + aspect_ratio(points, LEFT_EYE)) / 2,
            mar=aspect_ratio(points, MOUTH),
            pitch_deg=pitch_from_matrix(matrices[0]) if matrices else 0.0,
        )

    def close(self) -> None:
        self._landmarker.close()


class SimulatedAnalyzer:
    """The drawn face has no landmarks, so values come from the scenario itself."""

    source = "simulated"

    def __init__(self, player: ScenarioPlayer) -> None:
        self._player = player

    def analyze(self, sample: Sample) -> FaceObservation:
        state = self._player.snapshot().state
        return FaceObservation(
            ear=0.04 + 0.26 * state.eyes_open,
            mar=0.08 + 0.7 * state.yawn,
            pitch_deg=state.head_pitch_deg,
        )

    def close(self) -> None:
        pass
