"""heatmap.py: counting traced cells, gold replay, and the CLI end to end."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import heatmap

PACKS = Path(__file__).resolve().parents[2] / "packs"


def test_count_steps_counts_kinds_and_skips_marks_and_rejections():
    steps = [
        {"step": 1, "result": "accepted",
         "cells": {"avatar": [0, 0], "targets": [[1, 0]], "changed": [[1, 1]]}},
        {"step": 2, "result": "rejected", "cells": {"avatar": [0, 0]}},
        {"result": "reset", "reason": "lost"},
        {"step": 3, "result": "won", "cells": {"selected": [1, 1], "targets": [[9, 9]]}},
    ]
    assert heatmap.count_steps(steps, 2, 2) == [[1, 1], [0, 1]]
    assert heatmap.count_steps(steps, 2, 2, include_rejected=True) == [[2, 1], [0, 1]]
    assert heatmap.count_steps(steps, 2, 2, count=["changed"]) == [[0, 0], [0, 1]]


def test_parse_count_rejects_unknown_kinds():
    assert heatmap.parse_count("focus, changed") == ("focus", "changed")
    with pytest.raises(Exception):
        heatmap.parse_count("focus,elsewhere")


def test_gold_replay_follows_the_avatar():
    from engines.python.loader import load_pack

    game_def, levels = load_pack(PACKS / "box_builder")
    steps = heatmap.gold_steps(game_def, levels["bb_001"])
    assert all(s["result"] == "accepted" for s in steps)
    assert [s["cells"]["avatar"] for s in steps] == [[1, 1], [2, 1], [3, 1]]


def test_cli_writes_a_png_and_falls_back_to_changed_cells(tmp_path, capsys):
    trace = [
        {"attempt": 1, "step": 1, "action": {"action": "flood_red"},
         "result": "accepted", "cells": {"changed": [[0, 0], [1, 0]]}},
        {"attempt": 1, "result": "end", "outcome": "lost"},
    ]
    rec = {"type": "level", "model_id": "m", "pack_id": "flood_colors",
           "level_id": "fl_001", "success": False, "trace": trace}
    untraced = {**rec, "level_id": "fl_002"}
    del untraced["trace"]
    results = tmp_path / "run.jsonl"
    results.write_text("\n".join(json.dumps(r) for r in ({"type": "meta"}, rec, untraced)))

    assert heatmap.main([str(results), "--packs-dir", str(PACKS),
                         "--gold", "--out", str(tmp_path / "png")]) == 0
    out = capsys.readouterr()
    assert "| changed" in out.out
    assert "without a trace" in out.err
    png = tmp_path / "png" / "m__fl_001.png"
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
