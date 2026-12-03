"""Opaque-labels mode: every rule, no meaningful names (engines/python/opaque.py)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from bench import validate_labels
from engines.python.loader import load_pack
from engines.python.opaque import OpaqueLabelError, OpaqueLabels
from run_protocol import run_condition, run_protocol

RUNNER = Path(__file__).with_name("runner.py")

_GAME = {
    "layers": [{"id": "ground", "occupancy": "exactly_one", "default": "grass"}],
    "entityKinds": {
        "grass": {"layer": "ground", "tags": ["walkable"], "symbol": ".", "uiName": "Meadow"},
        "den": {"layer": "ground", "tags": ["walkable", "den_goal"], "symbol": "D", "uiName": "Fox Den",
                "params": {"depth": {"type": "integer"}},
                "description": "the fox sleeps here"},
    },
    "actions": [{"id": "trot", "params": {"direction": {
        "type": "direction", "values": ["up", "down", "left", "right"]}}}],
    "systems": [{"id": "nav", "type": "avatar_navigation", "config": {
        "moveAction": "trot", "groundLayer": "ground", "validGroundTags": ["walkable"]}}],
    "goalDescriptions": {"home": "Bring the fox home."},
}
_LEVEL = {
    "id": "fx_01",
    "board": {"size": [3, 1], "layers": {"ground": {"format": "sparse", "entries": [
        {"position": [2, 0], "kind": "den", "depth": 4}]}}},
    "state": {"avatar": {"enabled": True, "position": [0, 0]}},
    "goals": [{"id": "home", "type": "reach_target", "config": {"targetTag": "den_goal"}}],
    "loseConditions": [{"type": "max_actions", "config": {"limit": 3},
                        "description": "The fox is tired."}],
    "solution": {"goldPath": [{"action": "trot", "direction": "right"}] * 2},
}
_SPEC = {
    "description": "{action:trot} with {param:trot.direction} {value:trot.direction.right}: x+1.",
    "kinds": {"den": "the target, see {prop:depth}"},
    "goals": {"home": "Reach {kind:den}."},
    "lose": {"The fox is tired.": "Out of actions."},
    "forbidden": ["fox(?:es)?", "sleep\\w*"],
}


def _write(tmp: Path, spec: dict | None) -> Path:
    pack = tmp / "fx"
    (pack / "levels").mkdir(parents=True)
    (pack / "manifest.json").write_text(json.dumps(
        {"gameId": "fx", "title": "Foxtrot", "description": "A fox walks home."}))
    (pack / "game.json").write_text(json.dumps(_GAME))
    (pack / "levels" / "fx_01.json").write_text(json.dumps(_LEVEL))
    if spec is not None:
        (pack / "opaque_labels.json").write_text(json.dumps(spec))
    return pack


def _labels(tmp_path, spec=None, seed=0) -> OpaqueLabels:
    pack = _write(tmp_path, spec or _SPEC)
    game, levels = load_pack(pack)
    return OpaqueLabels.load(pack, game, levels["fx_01"], seed)


def _run(inputs: list[dict], *args: str, spec: dict | None = _SPEC):
    with tempfile.TemporaryDirectory() as tmp:
        _write(Path(tmp), spec)
        proc = subprocess.run(
            [sys.executable, str(RUNNER), "--pack", "fx", "--level", "fx_01",
             "--packs-dir", tmp, "--labels", "opaque", *args],
            input="".join(json.dumps(i) + "\n" for i in inputs),
            capture_output=True, text=True, timeout=60)
    return proc, [json.loads(x) for x in proc.stdout.splitlines() if x.strip()]


def test_the_rules_are_shown_and_the_names_are_not(tmp_path):
    labels = _labels(tmp_path, seed="0:fx")
    right = labels.alias_action({"action": "trot", "direction": "right"})
    den = labels.game_def.observation_name("den")
    proc, events = _run([])
    assert proc.returncode == 0, proc.stderr
    prompt = events[0]["prompt"]
    assert f"Reach {den}." in prompt and "the target, see q1" in prompt
    assert "q1=4" in prompt and f"{right['p1']}: x+1." in prompt
    assert right in events[0]["valid_actions"]
    for word in ("fox", "Fox", "trot", "direction", "depth", "ground", "Meadow", "sleeps"):
        assert word not in prompt, word


def test_aliases_round_trip_and_depend_on_the_seed(tmp_path):
    draws = set()
    for seed in range(8):
        labels = _labels(tmp_path / str(seed), seed=seed)
        for value in ("up", "down", "left", "right"):
            action = {"action": "trot", "direction": value}
            assert labels.resolve(labels.alias_action(action)) == action
        draws.add(json.dumps(labels.alias_action({"action": "trot", "direction": "up"})))
    assert len(draws) > 1


def test_a_run_is_won_through_the_aliases(tmp_path):
    right = _labels(tmp_path, seed="0:fx").alias_action({"action": "trot", "direction": "right"})
    proc, events = _run([right, right])
    assert events[-1]["event"] == "won", (proc.stderr, events[-1])
    assert json.dumps(right, sort_keys=True) in events[1]["prompt"].split("BOARD BEFORE")[0]


def test_feedback_never_names_an_original_label(tmp_path):
    labels = _labels(tmp_path, seed="0:fx")
    left = labels.alias_action({"action": "trot", "direction": "left"})
    proc, events = _run([{"action": left["action"]}, {"action": left["action"], "p1": "zz"},
                         left, left, left], "--max-attempts", "2")
    assert proc.returncode == 0, proc.stderr
    for event in events:
        text = event.get("prompt", "") + str(event.get("detail", ""))
        assert "trot" not in text and "direction" not in text
    lost = _run([labels.alias_action({"action": "trot", "direction": v}) for v in ("right", "left", "left")])
    assert lost[1][-1].get("loss_reason") == "Out of actions."


@pytest.mark.parametrize("mode", ["single", "fixed-n", "flex-n", "full"])
def test_every_mode_and_a_give_up_survive_the_leak_check(mode):
    proc, events = _run([{"action": "give_up"}], "--mode", mode, "--max-attempts", "2")
    assert proc.returncode == 0, proc.stderr
    if mode != "full":
        assert "PREVIOUS ATTEMPT: given up" in events[-1]["prompt"]


def test_the_models_own_words_are_kept_and_never_checked():
    proc, events = _run([{"action": "fox", "memory": "a fox with depth"}])
    assert proc.returncode == 0, proc.stderr
    prompt = events[-1]["prompt"]
    assert "a fox with depth" in prompt and 'LAST ACTION: {"action": "fox"} — REJECTED' in prompt


@pytest.mark.parametrize("change", [
    {"kinds": {}}, {"goals": {}}, {"lose": {}}, {"description": ""},
    {"kinds": {"den": "the {kind:nope}"}},
])
def test_an_incomplete_rewrite_is_refused(tmp_path, change):
    with pytest.raises(OpaqueLabelError):
        _labels(tmp_path, {**_SPEC, **change})


def test_a_leak_is_refused_instead_of_shown():
    proc, events = _run([], spec={**_SPEC, "kinds": {"den": "where foxes go"}})
    assert proc.returncode != 0 and "leaks 'foxes'" in proc.stderr and not events
    proc, events = _run([], spec=None)
    assert proc.returncode != 0 and "opaque_labels.json" in proc.stderr and not events


def test_the_condition_is_kept_apart_and_exclusive():
    opaque = {"labels": "opaque", "label_seed": 1}
    assert run_condition(opaque) != run_condition({})
    assert run_protocol(opaque) != run_protocol({"labels": "opaque"})
    assert run_protocol({"label_seed": 1}) == run_protocol({})
    validate_labels("opaque", False, False, "text", "normal", 1, "auto")
    for bad in [(True, False, "text", "normal", 1, "auto"), (False, True, "text", "normal", 1, "auto"),
                (False, False, "image", "normal", 1, "auto"), (False, False, "text", "shown", 1, "auto"),
                (False, False, "text", "normal", 2, "auto"), (False, False, "text", "normal", 1, "dart")]:
        with pytest.raises(ValueError):
            validate_labels("opaque", *bad)


def test_rewritten_shows_the_same_rules_under_the_real_names():
    right = {"action": "trot", "direction": "right"}
    proc, events = _run([right, right], "--labels", "rewritten")
    assert events[-1]["event"] == "won", (proc.stderr, events[-1])
    prompt = events[0]["prompt"]
    assert 'called "Foxtrot"' in prompt and "trot with direction right: x+1." in prompt
    assert "Reach Fox Den." in prompt and "D=Fox Den (the target, see depth)" in prompt
    assert "depth=4" in prompt and "sleeps" not in prompt and "Bring the fox" not in prompt
    assert right in events[0]["valid_actions"]
    assert run_condition({"labels": "rewritten"}) != run_condition({"labels": "opaque"})
    validate_labels("rewritten", False, False, "text", "normal", 1, "auto")


def test_explain_works_through_opaque_labels(tmp_path):
    right = _labels(tmp_path, seed="0:fx").alias_action({"action": "trot", "direction": "right"})
    proc, events = _run([right, {**right, "explanation": "east"}, {**right, "explanation": "east"}],
                        "--explain", "--min-moves-before-give-up", "1")
    assert events[-1]["event"] == "won", (proc.stderr, events[-1])
    assert [e["event"] for e in events].count("rejected") == 1
    assert "EXPLANATIONS REQUIRED" in events[0]["prompt"]
