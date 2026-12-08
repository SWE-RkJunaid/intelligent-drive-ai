from dataclasses import dataclass


@dataclass(frozen=True)
class Detection:
    class_id: int
    name: str
    conf: float
    xyxy: tuple[float, float, float, float]  # pixels of the original frame


@dataclass(frozen=True)
class Track:
    id: int
    class_id: int
    name: str
    conf: float
    xyxy: tuple[float, float, float, float]
