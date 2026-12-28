"""The G1 replay gate's comparison logic (the replay itself runs as its own CI step)."""

from __future__ import annotations

from refsentinel.bench import replay

BASE = {
    "detection_recall": 0.96,
    "false_alarm_rate": 0.08,
    "false_not_found_rate": 0.005,
    "retraction_recall": 0.98,
    "strict_accuracy": 0.82,
}


def test_within_tolerance_passes() -> None:
    now = {**BASE, "strict_accuracy": 0.815, "false_alarm_rate": 0.089}
    assert replay.regressions(now, BASE) == []


def test_drop_beyond_one_point_fails() -> None:
    now = {**BASE, "detection_recall": 0.94, "false_alarm_rate": 0.10}
    bad = replay.regressions(now, BASE)
    assert len(bad) == 2 and bad[0].startswith("detection_recall")


def test_improvement_never_fails() -> None:
    now = {**BASE, "strict_accuracy": 0.9, "false_alarm_rate": 0.01}
    assert replay.regressions(now, BASE) == []


def test_slice_is_deterministic() -> None:
    a = [it.id for it in replay.slice_items()]
    assert a == [it.id for it in replay.slice_items()] and len(a) >= 100
