from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import bench
from live_progress import (
    estimate_to_limit_seconds,
    load_progress_snapshots,
    progress_path,
    write_progress_snapshot,
)
from live_status import summarize_live


def test_atomic_snapshot_and_eta() -> None:
    now = datetime(2026, 8, 18, 10, 0, tzinfo=timezone.utc)
    snapshot = {
        "status": "running",
        "phase": "waiting_for_model",
        "output_key": "frontier_single",
        "model_id": "frontier",
        "pack_id": "pack",
        "level_id": "one",
        "started_at": (now - timedelta(hours=1)).isoformat(),
        "updated_at": now.isoformat(),
        "actions_total": 30,
        "action_limit": 120,
        "llm_calls": 30,
    }

    with TemporaryDirectory() as raw_dir:
        results_dir = Path(raw_dir)
        path = progress_path(results_dir, "frontier_single", "pack", "one")
        write_progress_snapshot(path, snapshot)
        loaded = load_progress_snapshots(results_dir)

    assert len(loaded) == 1
    assert loaded[0]["actions_total"] == 30
    assert estimate_to_limit_seconds(snapshot, now=now) == 3 * 3600


def test_live_summary_ignores_completed_snapshot() -> None:
    now = datetime(2026, 8, 18, 10, 0, tzinfo=timezone.utc)
    with TemporaryDirectory() as raw_dir:
        results_dir = Path(raw_dir)
        (results_dir / "meta.json").write_text(json.dumps({
            "total_work_items": 2,
            "action_timeout": 120,
        }))
        (results_dir / "frontier_single.jsonl").write_text(json.dumps({
            "type": "level",
            "pack_id": "pack",
            "level_id": "done",
            "success": False,
        }) + "\n")
        for level in ("done", "active"):
            write_progress_snapshot(
                progress_path(results_dir, "frontier_single", "pack", level),
                {
                    "status": "running",
                    "phase": "waiting_for_model",
                    "output_key": "frontier_single",
                    "model_id": "frontier",
                    "pack_id": "pack",
                    "level_id": level,
                    "started_at": (now - timedelta(hours=1)).isoformat(),
                    "updated_at": now.isoformat(),
                    "actions_total": 30,
                    "action_limit": 60,
                },
            )

        summary = summarize_live(results_dir, now=now)

    assert summary["completed"] == 1
    assert len(summary["active"]) == 1
    assert summary["active"][0]["level_id"] == "active"
    assert summary["queued_or_untracked"] == 0
    assert summary["eta_to_action_limits_seconds"] == 3600


def test_live_summary_marks_old_snapshot_stale() -> None:
    now = datetime(2026, 8, 18, 10, 0, tzinfo=timezone.utc)
    with TemporaryDirectory() as raw_dir:
        results_dir = Path(raw_dir)
        (results_dir / "meta.json").write_text(json.dumps({
            "total_work_items": 1,
            "action_timeout": 120,
        }))
        write_progress_snapshot(
            progress_path(results_dir, "frontier_single", "pack", "one"),
            {
                "status": "running",
                "phase": "waiting_for_model",
                "output_key": "frontier_single",
                "model_id": "frontier",
                "pack_id": "pack",
                "level_id": "one",
                "started_at": (now - timedelta(hours=1)).isoformat(),
                "updated_at": (now - timedelta(minutes=20)).isoformat(),
                "actions_total": 30,
                "action_limit": 60,
            },
        )

        summary = summarize_live(results_dir, now=now)

    assert summary["active"] == []
    assert len(summary["stale"]) == 1
    assert summary["queued_or_untracked"] == 0


def test_run_level_reports_live_actions() -> None:
    original_call_llm = bench.call_llm

    def fake_call_llm(*args, **kwargs):
        return (
            '{"action":"give_up"}',
            10.0,
            10,
            0,
            5,
            0.01,
            "",
        )

    snapshots: list[dict] = []
    bench.call_llm = fake_call_llm
    try:
        result = bench.run_level(
            "box_builder",
            "bb_001",
            {
                "id": "fixture",
                "model": "fixture",
                "connector": "fake",
                "local": False,
            },
            {"suffix": "", "reasoning": False},
            attempt_multiplier=1,
            total_multiplier=1,
            action_timeout=5,
            mode="single",
            runner="python",
            packs_dir=Path(__file__).parent.parent.parent / "packs",
            progress_callback=snapshots.append,
        )
    finally:
        bench.call_llm = original_call_llm

    waiting = [s for s in snapshots if s["phase"] == "waiting_for_model"]
    assert waiting
    assert waiting[0]["actions_total"] == 0
    assert waiting[-1]["action_limit"] == result["gold_path_length"]
    assert snapshots[-1]["status"] == "completed"
    assert snapshots[-1]["actions_total"] == result["actions_total"]


def test_model_errors_are_not_counted_as_gameplay_failures() -> None:
    class AuthenticationError(Exception):
        status_code = 401

    secret = "fixture-secret-api-key"
    for error, attempts in (
        (AuthenticationError(f"Invalid credentials: {secret}"), 1),
        (TimeoutError("Model request timed out"), 3),
    ):
        snapshots: list[dict] = []
        with (
            patch.object(bench, "call_llm", side_effect=error) as call,
            patch.object(bench.time, "sleep"),
            patch.dict(bench.os.environ, {"FIXTURE_API_KEY": secret}),
        ):
            result = bench.run_level(
                "box_builder", "bb_001",
                {"id": "fixture", "model": "fixture", "connector": "fake", "local": False},
                {"suffix": "", "reasoning": False},
                attempt_multiplier=1, total_multiplier=1,
                action_timeout=5, mode="single", runner="python",
                packs_dir=Path(__file__).parent.parent.parent / "packs",
                progress_callback=snapshots.append,
            )
        assert call.call_count == attempts
        assert result["llm_calls"] == result["actions_total"] == 0
        assert result["gold_path_length"] > 0
        assert result["resets"] == result["voluntary_resets"] == 0
        assert result["model_error_type"] == type(error).__name__
        assert result["llm_attempts"] == attempts
        assert result["cost_usd"] is None
        assert secret not in result["error"]
        assert snapshots[-1]["status"] == "error"
        assert not result["success"]


def test_unparseable_replies_retry_the_same_board_without_resets():
    truncated = '<think>Maybe {"action":"give_up"}'
    response = (truncated, 1, 4, 3, 3, 0.0, "")
    for mode in ("single", "fixed-n", "flex-n", "full"):
        with (patch.object(bench, "call_llm", return_value=response) as calls,
              patch.object(bench, "PARSE_RETRIES", 1)):
            result = bench.run_level(
                "box_builder", "bb_001",
                {"id": "fixture", "model": "fixture", "connector": "fake"},
                {}, attempt_multiplier=1, total_multiplier=1, mode=mode, runner="python",
                packs_dir=Path(__file__).resolve().parents[2] / "packs",
            )
        assert calls.call_count == result["llm_calls"] == 2
        assert calls.call_args_list[0] == calls.call_args_list[1]
        assert result["parse_retries"] == 1
        assert result["failure_reason"] == "unparseable_reply"
        assert not result["success"] and result["aggregate_score"] == 0
        assert "error" not in result
        assert result["actions_total"] == result["voluntary_resets"] == result["resets"] == 0


if __name__ == "__main__":
    test_atomic_snapshot_and_eta()
    test_live_summary_ignores_completed_snapshot()
    test_live_summary_marks_old_snapshot_stale()
    test_run_level_reports_live_actions()
    test_model_errors_are_not_counted_as_gameplay_failures()
    print("5 passed")
