"""Reflexes on real traces recorded on the phone (tests/fixtures/traces/<label>-<time>.jsonl).

Every trace starts with the phone lying still (the recording countdown), then the
labelled action. Each label lists the events that must fire and those that must
not; orientation changes are ignored. Skipped until fixtures exist.
"""

from pathlib import Path

import pytest

from joii.traces import read_trace, replay, replay_config

FIXTURES = Path(__file__).parent / "fixtures" / "traces"

# label: (must fire, must not fire)
EXPECTED = {
    "still": (set(), {"picked_up", "shaken", "freefall", "put_down"}),
    "pickup": ({"picked_up"}, {"shaken", "freefall"}),
    "putdown": ({"picked_up", "put_down"}, {"shaken", "freefall"}),
    "carry": ({"picked_up"}, {"shaken", "freefall"}),
    "shake": ({"shaken"}, set()),
    "gentle_shake": (set(), set()),  # to be decided from the recordings
    "tap_table": (set(), {"picked_up", "shaken", "freefall", "put_down"}),
    "drop_on_bed": ({"freefall"}, {"shaken"}),
}

TRACES = sorted(FIXTURES.glob("*.jsonl")) if FIXTURES.is_dir() else []


@pytest.mark.skipif(not TRACES, reason="no recorded traces in tests/fixtures/traces yet")
@pytest.mark.parametrize("path", TRACES, ids=[p.stem for p in TRACES])
def test_recorded_trace(path):
    trace = read_trace(path)
    assert trace.label in EXPECTED, f"no expectation for label {trace.label!r}"
    must, must_not = EXPECTED[trace.label]
    fired = {d.name for d in replay(trace, replay_config(trace, None)) if d.name != "orientation"}
    assert must <= fired, f"{path.name}: expected {sorted(must)}, got {sorted(fired)}"
    assert not (must_not & fired), f"{path.name}: should not fire {sorted(must_not & fired)}"
