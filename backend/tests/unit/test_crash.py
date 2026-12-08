import pytest

from app.core.config import CrashSettings
from app.safety.crash import CrashDetector


def drive(impact_g=0.0, speed_after=50.0, audio=0.1, until=3.0):
    """Cruise at 50 km/h, hit at t=10 s, and return the verdicts."""
    detector = CrashDetector(CrashSettings())
    verdicts = []
    for step in range(int((until + 2.0) * 20)):
        at = 8.0 + step * 0.05
        hit = abs(at - 10.0) < 0.001
        detector.add_speed(50.0 if at <= 10.0 else speed_after, at, False)
        detector.add_audio(audio if hit else 0.1, at, False)
        detector.add_impact(impact_g if hit else 0.0, at, False)
        verdict = detector.evaluate(at)
        if verdict:
            verdicts.append(verdict)
    return verdicts


@pytest.mark.parametrize(
    "inputs",
    [
        {"impact_g": 1.8, "audio": 0.45},  # pothole
        {"speed_after": 10.0},  # hard braking
        {"audio": 0.99},  # door slam
        {"impact_g": 3.9, "speed_after": 0.0, "audio": 0.99},  # below the impact limit
    ],
)
def test_everyday_events_are_not_crashes(inputs):
    assert drive(**inputs) == []


def test_an_unconfirmed_impact_is_dismissed():
    (verdict,) = drive(impact_g=5.0)
    assert verdict.kind == "dismissed"


@pytest.mark.parametrize(
    "inputs, signals",
    [
        ({"speed_after": 0.0}, ("impact", "speed_drop")),
        ({"audio": 0.95}, ("impact", "audio")),
    ],
)
def test_impact_with_one_more_signal_is_confirmed(inputs, signals):
    verdicts = drive(impact_g=5.0, **inputs)
    assert [(v.kind, v.severity) for v in verdicts] == [("confirmed", "warning")]
    assert verdicts[0].evidence.signals == signals


def test_all_three_signals_raise_the_severity():
    verdicts = drive(impact_g=6.0, speed_after=0.0, audio=0.98)
    assert verdicts[-1].severity == "critical"
    assert set(verdicts[-1].evidence.signals) == {"impact", "speed_drop", "audio"}


def test_a_severe_impact_needs_nothing_else():
    verdicts = drive(impact_g=9.0)
    assert [(v.kind, v.severity) for v in verdicts] == [("confirmed", "critical")]


def test_simulated_evidence_is_remembered():
    detector = CrashDetector(CrashSettings())
    detector.add_audio(0.99, 10.0, True)
    detector.add_impact(5.0, 10.0, False)
    assert detector.evaluate(10.0).evidence.is_simulated
