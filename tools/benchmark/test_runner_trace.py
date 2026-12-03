"""Runner --trace: one "trace" event per executed step, opt-in only.

Reuses the throwaway pack from test_runner_feedback.
"""
from __future__ import annotations

from test_runner_feedback import _LEFT, _SELECT, _level, _run

_RIGHT = {"action": "move", "direction": "right"}


def _trace(events: list[dict], *, cells: bool = False) -> list[dict]:
    """Trace entries; the per-step "cells" are dropped unless asked for."""
    drop = {"event"} if cells else {"event", "cells"}
    return [
        {k: v for k, v in e.items() if k not in drop}
        for e in events if e["event"] == "trace"
    ]


def test_trace_steps_record_the_cells_they_touch():
    events = _run([_SELECT, _RIGHT, _LEFT], "--trace")
    steps = [t for t in _trace(events, cells=True) if "step" in t]
    # No avatar here: the selected piece stands in for it, and the tap's
    # position parameter is the step's target.
    assert steps[0]["cells"] == {"selected": [0, 0], "targets": [[0, 0]]}
    # Moving the piece changes the cell it left and the cell it entered.
    assert steps[1]["cells"] == {"selected": [1, 0], "changed": [[0, 0], [1, 0]]}
    assert steps[2]["cells"] == {"selected": [0, 0], "changed": [[0, 0], [1, 0]]}
    marks = [t for t in _trace(events, cells=True) if "step" not in t]
    assert all("cells" not in t for t in marks)


def test_out_of_board_positions_are_not_targets():
    events = _run([{"action": "tap_cell", "position": [7, 0]}, _SELECT], "--trace")
    first = _trace(events, cells=True)[0]
    assert "targets" not in first.get("cells", {})


def test_trace_is_off_by_default_and_changes_nothing_else():
    inputs = [_LEFT, _SELECT, _LEFT, _LEFT, {"action": "give_up"}, _SELECT]
    plain = _run(inputs, "--max-attempts", "3")
    traced = _run(inputs, "--max-attempts", "3", "--trace")
    assert not _trace(plain)
    assert [e for e in traced if e["event"] != "trace"] == plain


def test_trace_records_rejections_losses_resets_and_give_ups():
    memo = {**_SELECT, "memory": "note"}
    events = _run([_LEFT, memo, _LEFT, _LEFT, {"action": "give_up"}, _SELECT],
                  "--max-attempts", "3", "--trace")
    assert _trace(events) == [
        {"attempt": 1, "step": 1, "action": _LEFT, "result": "rejected",
         "detail": "move is not legal in this state"},
        {"attempt": 1, "step": 2, "action": _SELECT, "result": "accepted"},
        {"attempt": 1, "step": 3, "action": _LEFT, "result": "accepted"},
        {"attempt": 1, "step": 4, "action": _LEFT, "result": "lost",
         "detail": "move limit of 2 reached"},
        {"attempt": 1, "result": "reset", "reason": "lost"},
        {"attempt": 2, "step": 5, "action": {"action": "give_up"},
         "result": "give_up"},
        {"attempt": 2, "result": "reset", "reason": "voluntary"},
        {"attempt": 3, "step": 6, "action": _SELECT, "result": "accepted"},
    ]


def test_trace_ends_with_the_run_outcome():
    events = _run([_SELECT, _LEFT, _LEFT], "--trace")
    trace = _trace(events)
    assert trace[-2]["result"] == "lost"
    assert trace[-1] == {"attempt": 1, "result": "end", "outcome": "lost",
                         "reason": "move limit of 2 reached"}
    assert events[-1]["event"] == "lost"

    level = _level(None)
    level["goals"] = [{"id": "g", "type": "board_match", "config": {
        "targetLayers": {"actors": [[None, {"kind": "red"}, None]]}}}]
    won = _run([_SELECT, _RIGHT], "--trace", level=level)
    assert won[-1]["event"] == "won"
    assert _trace(won)[-2:] == [
        {"attempt": 1, "step": 2, "action": _RIGHT, "result": "won"},
        {"attempt": 1, "result": "end", "outcome": "won"},
    ]


def test_trace_in_batch_mode_stops_when_the_run_ends():
    events = _run([{"actions": [_SELECT, _LEFT, _LEFT, _SELECT]}],
                  "--mode", "flex-n", "--max-n", "5", "--trace")
    results = [t.get("result") for t in _trace(events)]
    assert results == ["accepted", "accepted", "lost", "end"]


def test_run_level_returns_the_trace_only_when_asked():
    from pathlib import Path
    from unittest.mock import patch

    import pytest

    import bench

    reply = ('{"action":"give_up"}', 10.0, 10, 0, 5, 0.01, "")
    kwargs = dict(
        attempt_multiplier=1, total_multiplier=1, action_timeout=5,
        mode="single", packs_dir=Path(__file__).resolve().parents[2] / "packs",
    )
    model = {"id": "fixture", "model": "fixture", "connector": "fake", "local": False}
    variant = {"suffix": "", "reasoning": False}
    with patch.object(bench, "call_llm", return_value=reply):
        plain = bench.run_level("box_builder", "bb_001", model, variant,
                                runner="python", **kwargs)
        traced = bench.run_level("box_builder", "bb_001", model, variant,
                                 runner="auto", trace=True, **kwargs)
        with pytest.raises(ValueError, match="Python runner"):
            bench.run_level("box_builder", "bb_001", model, variant,
                            runner="dart", trace=True, **kwargs)
    assert "trace" not in plain
    assert traced["runner"] == "python"
    assert traced["trace"][0]["result"] == "give_up"
    assert "avatar" in traced["trace"][0]["cells"]
    assert traced["trace"][-1]["result"] == "end"
    assert traced["trace"][-1]["outcome"] == "lost"
