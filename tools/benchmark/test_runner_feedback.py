"""Runner loss/rejection feedback: loss_reason, PREVIOUS ATTEMPT, rejected
actions and the "board did not change" note.

Drives runner.py over stdin/stdout against a throwaway pack.
"""
from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
RUNNER = BENCH_DIR / "runner.py"

_GAME = {
    "layers": [
        {"id": "ground", "occupancy": "exactly_one", "default": "empty"},
        {"id": "actors", "occupancy": "zero_or_one"},
    ],
    "entityKinds": {
        "empty": {"layer": "ground", "tags": ["walkable"], "symbol": "."},
        "wall": {"layer": "ground", "tags": ["solid"], "symbol": "#"},
        "red": {"layer": "actors", "tags": ["actor"], "symbol": "R", "uiName": "Red piece"},
    },
    "actions": [
        {"id": "move", "params": {"direction": {"type": "direction",
                                                "values": ["up", "down", "left", "right"]}}},
        {"id": "tap_cell", "params": {"position": {"type": "position"}}},
    ],
    "systems": [
        {"id": "individual", "type": "individual_actors",
         "config": {"actorLayer": "actors", "groundLayer": "ground"}},
    ],
    "defaults": {"avatar": {"enabled": False}},
}


def _level(description: str | None) -> dict:
    lose = {"type": "max_actions", "config": {"limit": 2}}
    if description is not None:
        lose["description"] = description
    return {
        "id": "fb_01",
        "board": {"size": [3, 1], "layers": {
            "ground": {"format": "sparse", "entries": [{"position": [2, 0], "kind": "wall"}]},
            "actors": {"format": "sparse", "entries": [{"position": [0, 0], "kind": "red"}]},
        }},
        "state": {"avatar": {"enabled": False}},
        "goals": [{"id": "g", "type": "reach_target", "config": {"targetKind": "wall"}}],
        "loseConditions": [lose],
        "solution": {"goldPath": [{"action": "move", "direction": "right"}]},
    }


def _run(inputs: list[dict], *args: str, description: str | None = None,
         game: dict | None = None, level: dict | None = None) -> list[dict]:
    with tempfile.TemporaryDirectory() as tmp:
        pack = Path(tmp) / "fbpack"
        (pack / "levels").mkdir(parents=True)
        (pack / "manifest.json").write_text(json.dumps({"id": "fbpack", "title": "FB"}))
        (pack / "game.json").write_text(json.dumps(game or _GAME))
        (pack / "levels" / "fb_01.json").write_text(
            json.dumps(level or _level(description)))
        proc = subprocess.run(
            [sys.executable, str(RUNNER), "--pack", "fbpack", "--level", "fb_01",
             "--packs-dir", tmp, "--attempt-multiplier", "10",
             "--total-multiplier", "20", *args],
            input="".join(json.dumps(i) + "\n" for i in inputs),
            capture_output=True, text=True, timeout=60,
        )
    assert proc.returncode == 0, proc.stderr
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


_SELECT = {"action": "tap_cell", "position": [0, 0]}
_LEFT = {"action": "move", "direction": "left"}  # blocked by the edge: accepted, no change


def test_revised_reference_preserves_original_benchmark_caps():
    level = _level(None)
    level["solution"]["benchmarkBudgetLength"] = 11
    initial = _run([], "--attempt-multiplier", "2", "--total-multiplier", "3",
                   level=level)[0]
    assert initial["gold_path_length"] == 1
    assert initial["action_limit_per_attempt"] == 22
    assert initial["action_limit"] == 33


def test_full_attempt_native_cap_still_takes_precedence():
    level = _level(None)
    level["solution"]["benchmarkBudgetLength"] = 11
    initial = _run([], "--full-attempts", "--max-attempts", "3", level=level)[0]
    assert initial["gold_path_length"] == 1
    assert initial["action_limit_per_attempt"] == 2
    assert initial["action_limit"] == 6


def test_loss_reason_generic_and_description():
    events = _run([_SELECT, _LEFT, _LEFT])
    assert events[-1]["event"] == "lost"
    assert events[-1]["loss_reason"] == "move limit of 2 reached"
    events = _run([_SELECT, _LEFT, _LEFT], description="the lamp burned out")
    assert events[-1]["loss_reason"] == "the lamp burned out"


def test_previous_attempt_line_after_a_lost_attempt():
    events = _run([_SELECT, _LEFT, _LEFT], "--max-attempts", "2")
    states = [e for e in events if e["event"] == "state"]
    first_of_attempt_2 = states[-1]["prompt"]
    assert ("PREVIOUS ATTEMPT: lost — move limit of 2 reached\n"
            "CURRENT BOARD (first move of this attempt):\n") in first_of_attempt_2
    assert all("PREVIOUS ATTEMPT" not in s["prompt"] for s in states[:-1])


def test_previous_attempt_after_give_up_is_shown_once():
    events = _run([{"action": "give_up"}, _SELECT], "--max-attempts", "3")
    states = [e for e in events if e["event"] == "state"]
    assert "PREVIOUS ATTEMPT: given up\nCURRENT BOARD" in states[1]["prompt"]
    assert "PREVIOUS ATTEMPT" not in states[2]["prompt"]


def test_rejected_action_section_replaces_before_after():
    events = _run([_LEFT])  # moving with nothing selected is vetoed
    assert events[1]["event"] == "rejected"
    prompt = events[2]["prompt"]
    assert ('LAST ACTION: {"action": "move", "direction": "left"} — REJECTED '
            "(move is not legal in this state); no action was spent, the board "
            "is unchanged.\nCURRENT BOARD:\n") in prompt, prompt
    assert "BOARD BEFORE" not in prompt


def test_board_did_not_change_note_and_allowance():
    events = _run([_SELECT, _LEFT])
    prompt = [e for e in events if e["event"] == "state"][-1]["prompt"]
    assert ("Moves this attempt: 1 of 2 allowed (a tap that only selects is free)\nSelected: Red piece at (0,0)\n"
            "The board did not change.\n") in prompt, prompt


def test_a_selection_change_is_not_reported_as_no_change():
    """Selecting redraws no cell, but the `Selected:` status line changed, so
    the action did something and the note must not claim otherwise."""
    events = _run([_SELECT])
    prompt = [e for e in events if e["event"] == "state"][-1]["prompt"]
    assert "BOARD BEFORE:\nR.#\n" in prompt, prompt
    assert "Selected: Red piece at (0,0)\n\nCompare the two boards" in prompt, prompt
    assert "The board did not change." not in prompt, prompt


def test_delayed_observation_hides_selection_and_action_outcome_until_refresh():
    events = _run([{**_SELECT, "memory": "Check selection."}, _LEFT],
                  "--observation-interval", "2")
    initial, hidden, refreshed = [event for event in events if event["event"] == "state"]
    assert [event["observation_fresh"] for event in (initial, hidden, refreshed)] == [
        True, False, True,
    ]
    prompt = hidden["prompt"]
    assert "LAST OBSERVED BOARD:" in prompt
    assert "Selected: none" in prompt
    assert "Selected: Red piece" not in prompt
    assert "AVAILABLE ACTIONS:" not in prompt
    assert "Check selection." in prompt
    assert json.dumps(_SELECT, sort_keys=True) in prompt
    assert hidden["valid_actions"] == [{"action": "give_up"}]
    assert "Selected: Red piece" in refreshed["prompt"]
    assert "BOARD BEFORE:" not in refreshed["prompt"]


def test_delayed_observation_counts_rejected_submissions_and_restarts_on_loss():
    events = _run([_LEFT, _SELECT, _LEFT, _LEFT], "--observation-interval", "2",
                  "--max-attempts", "2")
    initial, hidden, refreshed, next_hidden, reset = [
        event for event in events if event["event"] == "state"
    ]
    assert [event["observation_fresh"] for event in
            (initial, hidden, refreshed, next_hidden, reset)] == [True, False, True, False, True]
    assert "REJECTED" not in hidden["prompt"]
    assert "rejected (" not in hidden["prompt"]
    assert "rejected (move is not legal in this state)" in refreshed["prompt"]
    assert "PREVIOUS ATTEMPT: lost" in reset["prompt"]
    assert "Selected: none" in reset["prompt"]
    assert "ACTIONS SUBMITTED SINCE" not in reset["prompt"]


def test_randomized_board_legend_is_the_only_difference_between_conditions():
    actions = [_SELECT, _LEFT, _LEFT]
    options = ("--max-attempts", "2", "--legend-seed", "29")
    shown = _run(actions, *options, "--board-legend", "shown", description="Red piece lost")
    hidden = _run(actions, *options, "--board-legend", "hidden", description="Red piece lost")
    assert len(shown) == len(hidden)

    alias = None
    for left, right in zip(shown, hidden):
        if left["event"] != "state":
            assert left == right
            continue
        header, body = left["prompt"].split("BOARD LEGEND:\n", 1)
        legend, board = body.split("\n\nGOAL:", 1)
        assert header + "\nGOAL:" + board == right["prompt"]
        assert "PIECE GUIDE:" in right["prompt"]
        assert "BOARD LEGEND:" not in right["prompt"]
        if alias is None:
            alias = next(row.split(" = ")[0] for row in legend.splitlines()
                         if row.endswith(" = Red piece"))
        assert f"{alias} = Red piece" in legend
        assert f"{alias} = Red piece" not in right["prompt"]
    assert "Selected: Red piece" not in hidden[1]["prompt"]
    assert f"Selected: {alias}" in hidden[1]["prompt"]
    assert "PREVIOUS ATTEMPT: lost — move limit of 2 reached" in hidden[-1]["prompt"]


def test_randomized_board_legend_changes_symbols_with_seed():
    first = _run([], "--board-legend", "shown", "--legend-seed", "29")[0]["prompt"]
    second = _run([], "--board-legend", "shown", "--legend-seed", "30")[0]["prompt"]
    assert first.split("CURRENT BOARD", 1)[1].splitlines()[1] != (
        second.split("CURRENT BOARD", 1)[1].splitlines()[1]
    )


def test_legend_answers_are_available_only_after_gameplay():
    events = _run([{"action": "give_up", "memory": "I found the wall."}],
                  "--board-legend", "hidden", "--legend-quiz", "--single-attempt")
    initial, terminal = events
    assert "legend_answers" not in initial
    assert set(terminal["legend_answers"].values()) == {"wall", "Red piece"}
    assert terminal["legend_memory"] == "I found the wall."


_STAMP_GAME = {
    "layers": [
        {"id": "ground", "occupancy": "exactly_one", "default": "empty"},
        {"id": "paper", "occupancy": "zero_or_one"},
        {"id": "ink", "occupancy": "zero_or_one"},
        {"id": "held", "occupancy": "zero_or_one"},
    ],
    "entityKinds": {
        "empty": {"layer": "ground", "tags": [], "symbol": "."},
        "only_red": {"layer": "paper", "tags": [], "symbol": "4", "uiName": "Red plate"},
        "ink_red": {"layer": "ink", "tags": [], "symbol": "r"},
        "ink_blue": {"layer": "ink", "tags": [], "symbol": "b", "uiName": "Blue ink"},
        "held_red": {"layer": "held", "tags": [], "symbol": "R"},
        "held_blue": {"layer": "held", "tags": [], "symbol": "B"},
        "slot_empty": {"layer": "held", "tags": [], "symbol": "o"},
    },
    "actions": [
        {"id": "move", "params": {"direction": {"type": "direction",
                                                "values": ["left", "right"]}}},
        {"id": "press", "params": {}},
    ],
    "systems": [
        {"id": "cursor", "type": "overlay_cursor", "config": {
            "moveAction": "move", "size": [1, 1], "carryLayers": ["held"]}},
        {"id": "stamp", "type": "region_transform", "config": {"operations": {"press": {
            "type": "exchange", "action": "press", "layers": ["ink", "held"],
            "pairs": [["ink_red", "held_red"], ["ink_blue", "held_blue"],
                      [None, "slot_empty"]],
            "restrict": {"layer": "paper", "accepts": {"only_red": ["ink_red"]}}}}}},
    ],
    "defaults": {"avatar": {"enabled": False}},
}

_STAMP_LEVEL = {
    "id": "fb_01",
    "board": {"size": [2, 1], "layers": {
        "paper": {"format": "sparse", "entries": [{"position": [0, 0], "kind": "only_red"}]},
        "held": {"format": "sparse", "entries": [{"position": [0, 0], "kind": "held_blue"},
                                                  {"position": [1, 0], "kind": "slot_empty"}]},
    }},
    "state": {"avatar": {"enabled": False},
              "overlay": {"position": [0, 0], "size": [1, 1]}},
    "goals": [{"id": "g", "type": "board_match", "config": {
        "layer": "ink", "target": [["ink_blue", None]]}}],
    "solution": {"goldPath": [{"action": "move", "direction": "right"}]},
}

_REASON = "Red plate at (0,0) refuses Blue ink"


def test_an_engine_veto_reason_is_the_rejection_detail():
    events = _run([{"action": "press"}], game=_STAMP_GAME, level=_STAMP_LEVEL)
    assert events[1] == {"event": "rejected", "action": {"action": "press"},
                         "reason": "illegal", "detail": _REASON}, events[1]
    assert (f'LAST ACTION: {{"action": "press"}} — REJECTED ({_REASON}); '
            "no action was spent") in events[2]["prompt"], events[2]["prompt"]


def test_an_anonymous_run_never_shows_the_veto_reason():
    """The reason names kinds; the harness shows the event detail to the agent,
    so an anonymous run keeps the generic text in the event too, naming the
    action by the submitted label rather than its real id."""
    events = _run([{"action": "a2"}], "--anon", "--observation", "harness",
                  game=_STAMP_GAME, level=_STAMP_LEVEL)
    rejected = [e for e in events if e["event"] == "rejected"]
    assert rejected and rejected[0]["detail"] == "a2 is not legal in this state", events
    assert all("Red plate" not in json.dumps(e) for e in events), events
    assert all("press" not in json.dumps(e) for e in events), events


def test_an_anonymous_rejection_detail_names_the_submitted_label():
    """Without a veto reason the generic event detail used to name the real
    action ("move is not legal ..."); the harness shows it to the agent."""
    move_left = {"action": "a1", "p1": "v2"}  # schema aliases: move, direction=left
    events = _run([move_left], "--anon", "--observation", "harness")
    assert events[1] == {"event": "rejected", "action": move_left,
                         "reason": "illegal",
                         "detail": "a1 is not legal in this state"}, events[1]
    assert all("move" not in e.get("detail", "") for e in events), events


def test_anonymous_last_action_echoes_the_submitted_label():
    # The select action is the fifth concrete label, even when it is the
    # only move currently offered. It unlocks right (a3) on the next turn.
    events = _run([{"action": "a5"}, {"action": "a3"}], "--anon")
    states = [e for e in events if e["event"] == "state"]
    assert 'AVAILABLE ACTIONS:\n{"action": "a5"}\n' in states[0]["prompt"]
    assert 'LAST ACTION: {"action": "a5"}\nBOARD BEFORE:' in states[1]["prompt"]
    assert 'LAST ACTION: {"action": "a3"}\nBOARD BEFORE:' in states[2]["prompt"]


def test_anonymous_last_action_label_in_a_fixed_n_batch():
    level = _level(None)
    level["loseConditions"][0]["config"]["limit"] = 9
    for mode in ("fixed-n", "flex-n", "full"):
        events = _run([{"actions": [{"action": "a5"}, {"action": "a3"}]}],
                      "--anon", "--mode", mode, "--step-size", "2", level=level)
        assert not any(e["event"] == "rejected" for e in events)
        assert events[-1]["actions_total"] == 2


def test_anonymous_schema_handles_unknown_values_and_echoes_the_choice():
    wrong = {"action": "a1", "p1": []}
    select = {"action": "a2", "p1": [0, 0]}
    events = _run([wrong, select], "--anon", "--anon-action-schema")
    assert "AVAILABLE ACTIONS:" not in events[0]["prompt"]
    assert '"p1": [x, y]' in events[0]["prompt"]
    assert events[1]["reason"] == "schema"
    assert "LAST ACTION: " + json.dumps(select) in events[-1]["prompt"]


_IMAGE_NOTE = "(See the attached image of the current board."


def test_image_mode_keeps_feedback_and_status_without_the_grid():
    events = _run([_LEFT, _SELECT, _LEFT, _LEFT], "--input", "image", "--max-attempts", "2")
    states = [e for e in events if e["event"] == "state"]
    assert all(s.get("image_b64") for s in states)
    assert all("Each character is one cell" not in s["prompt"] for s in states)
    assert all("GOAL: " in s["prompt"] for s in states)
    # Rejected action: the rejection line, then the image note as the board.
    rejected = states[1]["prompt"]
    assert ('REJECTED (move is not legal in this state); no action was spent, the board '
            "is unchanged.\nCURRENT BOARD:\n" + _IMAGE_NOTE) in rejected, rejected
    # Selecting: the ring is explained and the status lines follow the note;
    # the selection changed, so there is no "did not change" note.
    selected = states[2]["prompt"]
    assert ("BOARD BEFORE:\n(Not shown: only the current board is attached as an image.)\n"
            ) in selected, selected
    assert ("Image marks: a gold ring marks the selected piece.\n"
            "Moves this attempt: 0 of 2 allowed (a tap that only selects is free)\nSelected: Red piece at (0,0)\n\n"
            ) in selected, selected
    assert "The board did not change." not in selected
    assert "Compare the two boards" not in selected
    # The edge bump is accepted, costs a move and changes nothing.
    bumped = states[3]["prompt"]
    assert "Moves this attempt: 1 of 2 allowed (a tap that only selects is free)\nSelected: Red piece at (0,0)\n" in bumped
    assert "The board did not change.\n" in bumped
    # The second attempt opens with the previous attempt's loss.
    assert ("PREVIOUS ATTEMPT: lost — move limit of 2 reached\n"
            "CURRENT BOARD (first move of this attempt):\n" + _IMAGE_NOTE) in states[4]["prompt"]


def test_text_image_mode_keeps_the_grid_and_names_the_image_marks():
    events = _run([_SELECT], "--input", "text+image")
    states = [e for e in events if e["event"] == "state"]
    prompt = states[1]["prompt"]
    assert states[1].get("image_b64")
    assert "BOARD BEFORE:\nR.#\n" in prompt, prompt
    assert ("Selected: Red piece at (0,0)\n\n"
            "Compare the two boards") in prompt, prompt
    assert ("The attached image is a sprite rendering of the current board "
            "(same state as the text grid above).\n"
            "Image marks: a gold ring marks the selected piece.\n") in prompt, prompt


def test_anonymity_preserves_numeric_state_and_board_legend_readout_names():
    game = copy.deepcopy(_GAME)
    game["ui"] = {"readouts": [{"label": "Gauge", "variable": "meter"}]}
    level = _level(None)
    level["state"]["variables"] = {"meter": 4}
    actor = level["board"]["layers"]["actors"]["entries"][0]
    actor["tint"] = "violet"
    level["goals"] = [{"id": "g", "type": "param_match", "config": {
        "markerKind": "wall", "checkKind": "red", "checkParam": "tint", "checkValue": "violet",
    }}]
    anonymous = _run([], "--anon", game=game, level=level)[0]["prompt"]
    assert "tint" not in anonymous and "violet" not in anonymous
    key, value = re.search(r"where (p[0-9a-f]+) = (v[0-9a-f]+)", anonymous).groups()
    assert f"{key}={value}" in anonymous
    assert "Readout 1: 4" in anonymous and "Gauge" not in anonymous
    assert "0 of 2 allowed" in anonymous
    for legend in ("normal", "shown", "hidden"):
        prompt = _run([], "--board-legend", legend, game=game, level=level)[0]["prompt"]
        assert "Gauge: 4" in prompt


def test_anonymous_object_ids_and_queue_entries_hide_authored_names():
    level = _level(None)
    level["board"]["multiCellObjects"] = [{
        "id": "violet-container", "kind": "reservoir", "cells": [[1, 0]],
        "params": {"queue": ["red", "violet-marker", 3]},
    }]
    named = _run([], level=level)[0]["prompt"]
    anonymous = _run([], "--anon", level=level)[0]["prompt"]
    assert "violet-container" in named and "red → violet-marker → 3" in named
    for legend in ("shown", "hidden"):
        prompt = _run([], "--board-legend", legend, level=level)[0]["prompt"]
        assert "violet-container" in prompt
        assert "red → violet-marker → 3" in prompt
    assert all(word not in anonymous for word in ("violet", "reservoir"))
    assert re.search(r"queue: [A-Z] → v[0-9a-f]+ → 3", anonymous)


def test_terminal_playtest_keeps_board_sections(capsys):
    from play_anonymous import show_turn

    show_turn(
        "GOAL: Clear A\nLAST ACTION: {\"action\": \"a1\"}\n"
        "BOARD BEFORE:\nNA\n\nNumber values: (0,0)=2\n\n"
        "BOARD AFTER (current):\nAN\n\nNumber values: (1,0)=2\n\n"
        "Active region: (1,0)\n\nEntity state:\n  (0,0) A: p1=v1\n"
        "Moves this attempt: 1 of 3 allowed\n\n"
        "Compare the two boards to understand what happened.\n\n"
        "AVAILABLE ACTIONS:\n{\"action\": \"a2\"}\n"
    )
    output = capsys.readouterr().out
    assert "Number values: (0,0)=2" in output
    assert "Number values: (1,0)=2" in output
    assert "Active region:" in output and "Entity state:" in output
    assert "Moves this attempt: 1 of 3 allowed" in output
    assert "Compare the two boards" not in output


def test_catalog_includes_actions_requiring_an_initially_absent_kind():
    from engines.python._game_def import GameDef
    from engines.python._turn_engine import TurnEngine
    from engines.python.anon import stable_action_labels
    from engines.python.action_enum import enumerate_actions

    game = copy.deepcopy(_GAME)
    game["actions"].append({"id": "unlock", "entityKind": ["wall"], "params": {}})
    level = _level(None)
    definition = GameDef.from_dict(game)
    present = TurnEngine(definition, level).state
    level["board"]["layers"]["ground"]["entries"].clear()
    absent = TurnEngine(definition, level).state
    assert {"action": "unlock"} not in enumerate_actions(definition, absent)
    assert {"action": "unlock"} in enumerate_actions(definition, present)
    before, after = (stable_action_labels(definition, state) for state in (absent, present))
    assert before == after and {"action": "unlock"} in before.values()


def test_text_mode_has_no_image_notes():
    events = _run([_SELECT])
    prompt = [e for e in events if e["event"] == "state"][-1]["prompt"]
    assert "image" not in prompt.lower(), prompt
    assert all("image_b64" not in e for e in events)


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            try:
                fn()
                print(f"  ok    {name}")
            except AssertionError as exc:
                failed += 1
                print(f"  FAIL  {name}: {exc}")
    sys.exit(1 if failed else 0)


def test_give_up_resets_for_free_unless_it_uses_an_attempt():
    give_up = {"action": "give_up"}
    # Default: --max-attempts alone keeps the historical protocol, so a give_up
    # on the last attempt resets and the prompt wording is unchanged.
    plain = _run([give_up], "--max-attempts", "1")
    assert [e["event"] for e in plain] == ["state", "reset", "state"]
    assert "You have up to" not in plain[0]["prompt"]

    # Opt-in: the allowance is stated and the last attempt's give_up loses.
    counted = _run([give_up, give_up], "--max-attempts", "2", "--give-up-uses-attempt")
    events = [e["event"] for e in counted]
    assert events[-1] == "lost"
    assert events.count("reset") == 1
    assert "You have up to 2 attempts on this level." in counted[0]["prompt"]
