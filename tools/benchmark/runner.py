#!/usr/bin/env python3
"""Python game-loop runner for AI benchmarking.

Drop-in replacement for the compiled Dart runner (runner/runner).
Communicates via newline-delimited JSON on stdin/stdout — same protocol.

stdout → orchestrator: state / reset / rejected / won / lost events
stdin  ← orchestrator:
  single mode:  {"action": "...", ...params, "memory": "..."}
  other modes:  {"actions": [...], "memory": "..."} or single format

Usage (same flags as the Dart runner):
  python runner.py --pack number_cells --level nc_001 \\
      --packs-dir /path/to/packs \\
      --attempt-multiplier 2 --total-multiplier 3 --mode single
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Make the repo root importable so engines/python is on the path.
_REPO_ROOT = Path(__file__).parent.parent.parent.resolve()
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from engines.python.loader import load_pack
from engines.python._turn_engine import TurnEngine, TurnResult
from trace_cells import board_snapshot, step_cells
from engines.python.text_renderer import render as render_board
from engines.python.observation import build_prompt, readout_lines, status_fingerprint
from engines.python.goal_renderer import describe_loss, render_goals
from engines.python.anon import (
    build_anon_action_shapes,
    build_anon_kind_to_label,
    stable_action_labels,
    build_random_board_symbols,
    resolve_anon_action,
)
from engines.python.opaque import OpaqueLabelError, OpaqueLabels
from engines.python.action_enum import concrete_move_available, enumerate_actions
from engines.python.gold_path import benchmark_budget_length, gold_path_length

# Image renderer is only imported on demand (Pillow may not be installed
# on machines that only use text mode).
_render_board_image = None
def _get_renderer():
    global _render_board_image
    if _render_board_image is None:
        from board_image import render_board_image
        _render_board_image = render_board_image
    return _render_board_image

_PACKS_DIR = _REPO_ROOT / "packs"
# Two guards, because the two rejection kinds mean opposite things. Five
# unparseable payloads in a row says the agent cannot express itself and
# more turns will not help. Five *illegal* moves in a row says nothing of
# the sort: on a pack that makes you select a piece before moving it,
# probing for the selectable cell is how the board is read, and killing
# the run there ends it before the agent has played at all.
_MAX_CONSECUTIVE_SCHEMA = 5
_MAX_CONSECUTIVE_ILLEGAL = 25

# Short reasons for losses the runner itself decides (the engine's own losses
# are described from the level's lose conditions by `describe_loss`).
_REASON_HARNESS_CAP = "harness action cap reached"
_REASON_TOTAL_BUDGET = "total action budget exhausted"
_REASON_SCHEMA = "too many consecutive unparseable actions"
_REASON_ILLEGAL = "too many consecutive rejected actions"
_REASON_GIVE_UP = "given up"
_REASON_PLAN_ENDED = "plan ended without solving the level"


_SINGLE_ATTEMPT_EDITS = (
    ("Minimize total actions — give up early if stuck rather than wasting moves.\n",
     "Minimize total actions. You have exactly ONE attempt: there are no resets, "
     "and a loss ends the run.\n", 1),
    ('{"action": "give_up"} — reset and start a fresh attempt',
     '{"action": "give_up"} — stop playing; this ends the run as a loss (there is no second attempt)', 1),
    ('"Dead end. Must try a different approach."', '"Dead end; stopping."', None),
)


def _single_attempt_prompt(prompt: str) -> str:
    """Rewrite the shared prompt's retry wording for --single-attempt runs.

    The prompt builder (kept byte-identical with the Dart runner) promises a
    give_up resets the board. Under --single-attempt it ends the run, so the
    agent must be told that instead. Each required phrase must be present:
    a silent miss would leave the agent believing it can retry."""
    for old, new, required in _SINGLE_ATTEMPT_EDITS:
        # --min-moves-before-give-up already dropped the "give up early" advice.
        if old.startswith("Minimize total actions") and old not in prompt:
            old = "Minimize total actions.\n"
        if required is not None and prompt.count(old) != required:
            _die(f"--single-attempt: prompt wording changed; expected {required}x {old!r}")
        prompt = prompt.replace(old, new)
    return prompt


def _out(obj: dict) -> None:
    print(json.dumps(obj), flush=True)


def _validate_params(game_def, action_id: str, params: dict) -> str | None:
    """Check one action's params against game.json. Returns an error, or None.

    Without this the engine receives whatever the model typed. A bad value is
    either swallowed (avatar_navigation reads an unknown direction as a zero
    delta, so the turn is "accepted" and burns an action) or fatal
    (individual_actors calls Pos.from_json, which raises on a non-pair and
    kills the runner process). Catching it here makes both cases a rejection
    the orchestrator can count, and keeps engine semantics untouched.
    """
    spec = next((a for a in game_def.actions if a["id"] == action_id), None)
    if spec is None:
        return f"unknown action {action_id!r}"
    declared: dict = spec.get("params") or {}

    for name in params:
        if name not in declared:
            return f"{action_id} takes no parameter {name!r}"
    for name, pspec in declared.items():
        if name not in params:
            return f"{action_id} requires parameter {name!r}"
        value = params[name]
        values = pspec.get("values")
        ptype = pspec.get("type")
        if values:
            if value not in values:
                return f"{name!r} must be one of {list(values)}, got {value!r}"
        elif ptype == "position":
            if (
                not isinstance(value, (list, tuple))
                or len(value) != 2
                or not all(isinstance(c, int) and not isinstance(c, bool) for c in value)
            ):
                return f"{name!r} must be an [x, y] pair of integers, got {value!r}"
        elif ptype == "integer":
            if not isinstance(value, int) or isinstance(value, bool):
                return f"{name!r} must be an integer, got {value!r}"
        elif ptype == "string":
            if not isinstance(value, str):
                return f"{name!r} must be a string, got {value!r}"
    return None


def _die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def _level_action_cap(level_def: dict) -> int | None:
    """The action budget the level itself declares, if it declares one.

    A `max_actions` lose condition is the number a human plays against, so it is
    the only per-attempt cap with meaning outside the harness. The multiplier
    caps are a harness convention layered on top, and where the two disagree the
    engine wins anyway — it ends the attempt without consulting us.
    """
    for condition in level_def.get("loseConditions") or []:
        if condition.get("type") != "max_actions":
            continue
        limit = (condition.get("config") or {}).get("limit")
        if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
            return limit
    return None



def main() -> None:
    parser = argparse.ArgumentParser(description="Python GridPonder benchmark runner")
    parser.add_argument("--pack", "-p", required=True, help="Pack ID")
    parser.add_argument("--level", "-l", required=True, help="Level ID")
    parser.add_argument("--packs-dir", default=None, help="Absolute path to packs/ directory")
    parser.add_argument("--attempt-multiplier", type=int, default=2)
    parser.add_argument("--total-multiplier", type=int, default=3)
    parser.add_argument(
        "--single-attempt", action="store_true",
        help="One attempt only: give_up ends the run as a loss instead of "
             "resetting the board, and the prompt tells the agent so.",
    )
    parser.add_argument(
        "--give-up-uses-attempt",
        action="store_true",
        default=False,
        help="Count a voluntary give_up against --max-attempts: giving up on "
             "the last attempt ends the run as a loss, and the prompt states "
             "the attempt allowance. Without this a give_up resets for free "
             "and only the total budget ends the run.",
    )
    parser.add_argument(
        "--fresh-attempts",
        action="store_true",
        default=False,
        help="Make every attempt an independent sample: memory is cleared on "
             "reset, no PREVIOUS ATTEMPT line is shown, and the prompt reads "
             "as a first attempt (attempt 1, actions counted from 0). Use with "
             "--max-attempts for variance runs.",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=None,
        help="How many attempts the agent gets before the run ends. At the "
             "default of 1 a loss ends the run, which is the historical "
             "behaviour. Above 1 a lost attempt resets the board and costs "
             "one attempt instead, so a run can report how many times the "
             "agent actually lost rather than just whether it failed. The "
             "total action budget still applies across all attempts.",
    )
    parser.add_argument(
        "--full-attempts",
        action="store_true",
        default=False,
        help="Give every attempt the level's own action budget, and make the "
             "run's total the sum of them. Without this the total is a "
             "multiple of the gold path and is *shared*, so attempt 2 inherits "
             "whatever attempt 1 left behind and a later attempt can be cut "
             "off mid-solve — which measures budget arithmetic rather than the "
             "puzzle. Levels that declare no max_actions keep the multiplier "
             "cap as their per-attempt budget.",
    )
    parser.add_argument(
        "--mode",
        choices=["single", "fixed-n", "flex-n", "full"],
        default="single",
    )
    parser.add_argument("--step-size", type=int, default=1)
    parser.add_argument("--max-n", type=int, default=None)
    parser.add_argument(
        "--observation-interval", type=int, default=1, metavar="N",
        help="Reveal the board every N submitted actions in single mode. "
             "Between updates, show the last observed board and the submitted "
             "actions without their outcomes.",
    )
    parser.add_argument("--anon", action="store_true", default=False)
    labels = parser.add_mutually_exclusive_group()
    labels.add_argument("--anon-stable-labels", action="store_true", help="Explicit default for --anon")
    labels.add_argument("--anon-action-schema", action="store_true", help="Use anonymous action parameters")
    parser.add_argument("--board-legend", choices=["normal", "shown", "hidden"], default="normal")
    parser.add_argument("--legend-seed", type=int, default=0)
    parser.add_argument("--legend-quiz", action="store_true")
    parser.add_argument(
        "--no-rules",
        action="store_true",
        default=False,
        help="Show the real board, symbols, kind names and actions but none "
             "of the pack's rule text (no game description, no kind "
             "descriptions, no goal prose, no rule prose in status headers, "
             "no authored loss or veto reasons). Not combinable with --anon "
             "or --observation harness.",
    )
    parser.add_argument(
        "--labels", choices=["original", "opaque", "rewritten"], default="original",
        help="'opaque' keeps every rule but replaces kind, action, parameter "
             "and direction names with meaningless labels, using the pack's "
             "authored opaque_labels.json (see engines/python/opaque.py). "
             "'rewritten' shows that same rule text with the real names. "
             "Rules-given text paper observations only.",
    )
    parser.add_argument("--label-seed", type=int, default=0)
    parser.add_argument(
        "--explain",
        action="store_true",
        default=False,
        help="Require a non-empty \"explanation\" string on every action "
             "object (give_up included). An action without one is refused "
             "as a schema rejection, which costs no move. The prompt states "
             "the rule and shows it in every example.",
    )
    parser.add_argument(
        "--min-moves-before-give-up",
        type=int,
        default=0,
        metavar="K",
        help="Refuse give_up (schema rejection, no cost) until K moves were "
             "made in the current attempt, and drop the prompt's 'give up "
             "early if stuck' advice. 0 (default) keeps the historical prompt.",
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        default=False,
        help="Also emit one 'trace' event per executed step (action, "
             "rejection, loss, reset, give_up, end of run), as the agent saw "
             "it. Off by default; other events are unchanged.",
    )
    parser.add_argument(
        "--observation",
        choices=["full", "harness"],
        default="full",
        help="Observation payload: 'full' (prompt + valid_actions, used by "
             "bench.py) or 'harness' (board-only, no legal-move list, no "
             "gold-path length — used by the agent-harness benchmark).",
    )
    parser.add_argument(
        "--input",
        choices=["text", "image", "text+image"],
        default="text",
        help="What the model sees: text only (default), image only, or both. "
             "Anon mode forces text (image carries no semantic anonymisation).",
    )
    args = parser.parse_args()
    observation_interval = args.observation_interval
    if observation_interval < 1:
        parser.error("--observation-interval must be at least 1")
    if observation_interval > 1 and (
        args.mode != "single" or args.anon or args.observation == "harness"
    ):
        parser.error("delayed observations require single mode and named paper observations")

    pack_id: str = args.pack
    level_id: str = args.level
    packs_dir = Path(args.packs_dir) if args.packs_dir else _PACKS_DIR
    attempt_mul: int = args.attempt_multiplier
    total_mul: int = args.total_multiplier
    max_attempts: int = max(1, args.max_attempts or 1)
    single_attempt: bool = bool(args.single_attempt)
    fresh_attempts: bool = bool(args.fresh_attempts)
    if single_attempt:
        max_attempts = 1
    mode: str = args.mode
    step_size: int = args.step_size
    max_n: int | None = args.max_n
    anon: bool = args.anon
    no_rules: bool = args.no_rules
    board_legend = args.board_legend
    randomized_symbols = board_legend != "normal"
    if args.legend_quiz and not randomized_symbols:
        parser.error("--legend-quiz requires a shown or hidden board legend")
    if (args.anon_stable_labels or args.anon_action_schema) and (not anon or args.observation == "harness"):
        parser.error("anonymous prompt label options require --anon and --observation full")
    if randomized_symbols and (anon or no_rules or args.input != "text" or args.observation == "harness"):
        parser.error("randomized board symbols require rules-given text paper observations")
    if no_rules and (anon or args.observation == "harness"):
        _die("--no-rules cannot be combined with --anon or --observation harness")
        return
    opaque_labels = args.labels != "original"
    explain_mode: bool = args.explain
    min_moves_give_up: int = max(0, args.min_moves_before_give_up)
    if opaque_labels and (anon or no_rules or randomized_symbols or args.input != "text"
                          or observation_interval > 1 or args.observation == "harness"):
        parser.error("opaque labels require rules-given text paper observations")
    observation_mode: str = args.observation
    input_mode: str = args.input
    # Anon mode would defeat itself if we shipped a sprite-rendered board, so
    # silently force text-only when both flags are combined.
    if anon and input_mode != "text":
        input_mode = "text"
    include_image = input_mode in ("image", "text+image")

    # ── Load pack ─────────────────────────────────────────────────────────────
    pack_dir = packs_dir / pack_id
    try:
        game_def, levels = load_pack(pack_dir)
    except Exception as e:
        _die(f'Cannot load pack "{pack_id}": {e}')
        return

    if level_id not in levels:
        _die(f'Level "{level_id}" not found in pack "{pack_id}".')
        return

    level_def = levels[level_id]
    gold_path_len = gold_path_length(level_def)
    budget_len = benchmark_budget_length(level_def)

    limit_per_attempt = (
        attempt_mul * budget_len if budget_len > 0 else max(10, min(attempt_mul * 10, 60))
    )
    limit_total = (
        total_mul * budget_len if budget_len > 0 else max(10, min(total_mul * 10, 100))
    )
    if args.full_attempts:
        limit_per_attempt = _level_action_cap(level_def) or limit_per_attempt
        limit_total = limit_per_attempt * max_attempts

    # Anon mode: build stable kind→label map for the whole run.
    kind_symbol_overrides: dict[str, str] | None = (
        build_anon_kind_to_label(game_def) if anon else None
    )
    if randomized_symbols:
        kind_symbol_overrides = build_random_board_symbols(
            game_def, f"{args.legend_seed}:{pack_id}:{level_id}"
        )

    # The engine plays the real definitions; prompts use these.
    opaque: OpaqueLabels | None = None
    if opaque_labels:
        try:
            opaque = OpaqueLabels.load(pack_dir, game_def, level_def,
                                       f"{args.label_seed}:{pack_id}",
                                       names="opaque" if args.labels == "opaque" else "original")
        except OpaqueLabelError as e:
            _die(str(e))
            return
    prompt_game = opaque.game_def if opaque else game_def
    prompt_level = opaque.level_def if opaque else level_def

    engine = TurnEngine(game_def, level_def)
    legend_answers = {}
    if args.legend_quiz:
        opening_board = render_board(
            engine.state, game_def, include_legend=False,
            kind_symbol_overrides=kind_symbol_overrides, level_def=level_def,
            randomized_symbols=True,
        )
        opening_grid = opening_board.splitlines()[:engine.state.board.height]
        visible_symbols = set("".join(opening_grid))
        visible_symbols.update(
            kind_symbol_overrides.get(obj.kind, "?")
            for obj in engine.state.board.multi_cell_objects
        )
        legend_answers = {
            symbol: game_def.observation_name(kind)
            for kind, symbol in kind_symbol_overrides.items()
            if symbol in visible_symbols
        }

    attempt_number = 1
    total_game_actions = 0
    give_up_count = 0
    # Attempts the agent lost outright, as opposed to abandoning or running
    # out of room in. Only meaningful when max_attempts > 1.
    losses = 0
    memory = ""
    consecutive_schema = 0
    consecutive_illegal = 0

    # Rejections are split because they mean opposite things: a schema
    # rejection says the agent could not express itself (friction, a docs or
    # level defect), an illegal one says it expressed itself fine and the board
    # said no (ordinary probing). See harness/metrics.py.
    rejected_schema = 0
    rejected_illegal = 0

    schema_anon = anon and (observation_mode == "harness" or args.anon_action_schema)
    action_shapes, anon_action_table = build_anon_action_shapes(game_def) if schema_anon else (None, {})
    action_labels = stable_action_labels(game_def, engine.state) if anon and not schema_anon else None

    # Repeated-state tracking, scoped per attempt (cycles within an attempt
    # signal "model is stuck looping"). The initial state of each attempt
    # is pre-seeded so a turn that lands back on it counts as a repeat.
    seen_states: set = {engine.state_key()}
    repeated_state_count = 0

    last_action: dict | None = None
    # Echo the submitted representation, including schema arguments if present.
    last_action_label: str | None = None
    prev_board_text: str | None = None
    prev_inventory: str | None = None
    prev_status: str | None = None
    # How the previous attempt ended, shown once on the next attempt's first
    # prompt; and the most recent submission when it was rejected.
    previous_attempt: str | None = None
    last_rejected: tuple[dict, str] | None = None
    submitted_actions: list[dict] = []
    submission_outcomes: list[str] = []
    observed_state = engine.state
    observed_total = 0
    trace_on: bool = bool(args.trace)
    trace_step = 0
    # Board contents as of the last traced step, so each step can list the
    # cells it changed.
    trace_board = board_snapshot(engine.state) if trace_on else None

    # ── Helpers ───────────────────────────────────────────────────────────────

    def trace_mark(entry: dict) -> None:
        """Emit one trace entry (only under --trace). Entries describe what
        the agent saw: submitted actions and the prompt's rejection text."""
        if trace_on:
            _out({"event": "trace", "attempt": attempt_number, **entry})

    def trace_action(action_input: dict, result: str,
                     detail: str | None = None) -> None:
        nonlocal trace_step, trace_board
        if not trace_on:
            return
        trace_step += 1
        entry: dict = {
            "step": trace_step,
            "action": {k: v for k, v in action_input.items() if k != "memory"},
            "result": result,
        }
        if detail is not None:
            entry["detail"] = detail
        cells = step_cells(game_def, engine.state, level_def, action_input, trace_board)
        trace_board = board_snapshot(engine.state)
        if cells:
            entry["cells"] = cells
        trace_mark(entry)

    def trace_accepted(action_input: dict, result) -> None:
        if engine.is_won:
            trace_action(action_input, "won")
        elif engine.is_lost:
            trace_action(action_input, "lost", engine_loss_reason(result))
        else:
            trace_action(action_input, "accepted")

    def emit_state() -> None:
        nonlocal previous_attempt, observed_state, observed_total
        total_now = total_game_actions + give_up_count
        observation_actions = tuple(submitted_actions)
        observation_outcomes: tuple[str, ...] = ()
        if len(submitted_actions) == observation_interval:
            observation_outcomes = tuple(submission_outcomes)
            submitted_actions.clear()
            submission_outcomes.clear()
        hidden = bool(submitted_actions)
        valid_actions = [] if hidden else enumerate_actions(game_def, engine.state, engine=engine)
        if observation_interval > 1 and not hidden:
            observed_state = engine.state.copy()
            observed_total = total_now
        prompt_state = observed_state if hidden else engine.state

        if opaque:
            valid_actions = opaque.alias_actions(valid_actions)

        if observation_mode == "harness":
            inv = engine.state.avatar.item if engine.state.avatar.enabled else None
            # The inventory holds a kind id. Emitting it raw would print
            # "torch" next to a board legend that calls the same kind "H",
            # handing an anonymous run the very name it is meant to hide.
            if inv is not None and anon:
                inv = kind_symbol_overrides.get(inv, "?")
            event = {
                "event": "state",
                "board_text": render_board(
                    engine.state, game_def,
                    kind_symbol_overrides=kind_symbol_overrides,
                    level_def=level_def,
                ),
                "goals": render_goals(
                    level_def, engine.state, game_def,
                    anonymize=anon,
                    kind_to_label=kind_symbol_overrides,
                ),
                "inventory": str(inv) if inv is not None else "",
                "readouts": readout_lines(
                    game_def, engine.state, anonymize=anon),
                "moves_this_attempt": engine.state.action_count,
                "actions_total": total_now,
                "attempt": attempt_number,
                "level_id": level_id,
                "pack_id": pack_id,
            }
            _out(event)
            return

        # The image is rendered first so the prompt can explain the marks
        # it carries (selection ring, overlay frame, hidden-item insets).
        png: bytes | None = None
        image_marks: list[str] | None = None
        if include_image:
            png, image_marks = _get_renderer()(game_def, prompt_state, pack_dir, level_def)

        shown_last = last_action if observation_interval == 1 else None
        if opaque and shown_last is not None:
            shown_last = opaque.alias_action(shown_last)
        prompt = build_prompt(
            prompt_game,
            prompt_level,
            prompt_state,
            attempt_number=1 if fresh_attempts else attempt_number,
            total_actions=(observed_total if hidden
                           else engine.state.action_count if fresh_attempts else total_now),
            last_action=shown_last,
            previous_board_text=prev_board_text if observation_interval == 1 else None,
            previous_inventory=prev_inventory if observation_interval == 1 else None,
            previous_status=prev_status if observation_interval == 1 else None,
            anonymize=anon,
            no_rules=no_rules,
            kind_symbol_overrides=kind_symbol_overrides,
            inference_mode=mode,
            step_size=step_size,
            max_n=max_n,
            memory=memory,
            text_board=(input_mode != "image"),
            attach_image=include_image,
            valid_actions=valid_actions,
            previous_attempt=previous_attempt,
            rejected_action=last_rejected[0] if last_rejected else None,
            rejection_detail=last_rejected[1] if last_rejected else None,
            image_marks=image_marks,
            last_action_label=last_action_label if anon else None,
            action_shapes=action_shapes, action_labels=action_labels,
            observation_interval=observation_interval,
            observation_actions=observation_actions,
            observation_outcomes=observation_outcomes,
            board_legend=board_legend,
            opaque=opaque,
            explain=explain_mode,
            min_moves_before_give_up=min_moves_give_up,
        )
        if single_attempt or (args.give_up_uses_attempt and max_attempts == 1):
            prompt = _single_attempt_prompt(prompt)
        elif args.give_up_uses_attempt:
            discovery_instruction = (
                "Use observations to infer the rules and revise your plan when an attempt fails. "
                if no_rules else ""
            )
            # The header's first advice line differs under --min-moves-before-give-up.
            advice = ("Minimize total actions — give up early if stuck rather than wasting moves."
                      if min_moves_give_up == 0 else "Minimize total actions.\n")
            assert advice in prompt
            prompt = prompt.replace(
                advice.rstrip("\n"),
                f"You have up to {max_attempts} attempts on this level. "
                f"{discovery_instruction}"
                f"{'' if fresh_attempts else 'Your memory notes carry over when the board resets. '}"
                "Minimize actions while trying to solve.",
                1,
            )
            if attempt_number >= max_attempts:
                prompt = prompt.replace(
                    " — reset and start a fresh attempt",
                    " — stop playing and end the run",
                )
        previous_attempt = None

        event: dict = {
            "event": "state",
            "prompt": prompt,
            "valid_actions": [*valid_actions, {"action": "give_up"}],
            "actions_this_attempt": engine.state.action_count,
            "actions_total": total_now,
            "action_limit_per_attempt": limit_per_attempt,
            "action_limit": limit_total,
            "attempt": attempt_number,
            "gold_path_length": gold_path_len,
            "level_id": level_id,
            "pack_id": pack_id,
            "inference_mode": mode,
            "input_mode": input_mode,
        }
        if observation_interval > 1:
            event["observation_fresh"] = not hidden
        if png is not None:
            import base64
            event["image_b64"] = base64.b64encode(png).decode("ascii")
        if mode == "fixed-n":
            event["step_size"] = step_size
        elif mode == "flex-n":
            event["max_n"] = max_n
        _out(event)

    def do_reset(reason: str, loss_reason: str | None = None) -> None:
        nonlocal attempt_number, last_action, prev_board_text, prev_inventory, prev_status, seen_states
        nonlocal previous_attempt, last_rejected, last_action_label, memory, trace_board
        trace_mark({"result": "reset", "reason": reason})
        engine.reset()
        if trace_on:
            trace_board = board_snapshot(engine.state)
        submitted_actions.clear()
        submission_outcomes.clear()
        attempt_number += 1
        last_action = None
        last_action_label = None
        last_rejected = None
        if reason == "lost":
            previous_attempt = f"lost — {loss_reason}"
        elif reason == "limit":
            previous_attempt = f"ended — {_REASON_HARNESS_CAP}"
        else:
            previous_attempt = _REASON_GIVE_UP
        prev_board_text = None
        prev_inventory = None
        prev_status = None
        seen_states = {engine.state_key()}
        if fresh_attempts:
            memory = ""
            previous_attempt = None
        _out({
            "event": "reset",
            "attempt": attempt_number,
            "reason": reason,
            "actions_total": total_game_actions + give_up_count,
        })

    def record_state() -> None:
        """Note the current engine state. Counts a repeat if seen this attempt."""
        nonlocal repeated_state_count
        key = engine.state_key()
        if key in seen_states:
            repeated_state_count += 1
        seen_states.add(key)

    def _terminal(event: str) -> dict:
        result = {
            "event": event,
            "actions_this_attempt": engine.state.action_count,
            "actions_total": total_game_actions + give_up_count,
            "attempts": attempt_number,
            "losses": losses,
            "gold_path_length": gold_path_len,
            "repeated_states": repeated_state_count,
            "rejected_schema": rejected_schema,
            "rejected_illegal": rejected_illegal,
        }
        if args.legend_quiz:
            result["legend_answers"] = legend_answers
            result["legend_memory"] = memory
        return result

    def won_event() -> dict:
        trace_mark({"result": "end", "outcome": "won"})
        return _terminal("won")

    def lost_event(loss_reason: str) -> dict:
        trace_mark({"result": "end", "outcome": "lost", "reason": loss_reason})
        return {**_terminal("lost"), "loss_reason": loss_reason}

    def engine_loss_reason(result) -> str:
        return describe_loss(prompt_level, result.lose_reason, anonymize=anon or randomized_symbols,
                             no_rules=no_rules)

    def end_attempt(reason: str, loss_reason: str | None = None) -> bool:
        """Close the current attempt. True when that ends the whole run.

        A lost attempt used to end the run outright, which made "how often did
        the agent lose" a yes/no question. With attempts to spare the board
        resets and the loss is recorded instead, so a run can report "solved on
        attempt 3 after two losses" rather than only "failed".
        """
        nonlocal losses
        if reason == "lost":
            losses += 1
        if attempt_number >= max_attempts:
            return True
        do_reset(reason=reason, loss_reason=loss_reason)
        return False

    def reject(action_input: dict, reason: str, detail: str,
               prompt_detail: str | None = None) -> None:
        """Emit one rejection under its counter. `reason` is schema|illegal.

        `prompt_detail` is what the next prompt says about it (defaults to
        `detail`; anonymous runs pass a version that names no real action)."""
        nonlocal rejected_schema, rejected_illegal
        nonlocal consecutive_schema, consecutive_illegal
        nonlocal prev_board_text, prev_inventory, prev_status, last_rejected
        last_rejected = (
            {k: v for k, v in action_input.items() if k not in ("memory", "explanation")},
            prompt_detail if prompt_detail is not None else detail,
        )
        if observation_interval > 1:
            submission_outcomes.append(f"rejected ({last_rejected[1]})")
        if reason == "schema":
            rejected_schema += 1
            consecutive_schema += 1
        else:
            rejected_illegal += 1
            consecutive_illegal += 1
        prev_board_text = None
        prev_inventory = None
        prev_status = None
        trace_action(action_input, "rejected", last_rejected[1])
        _out({
            "event": "rejected",
            "action": action_input,
            "reason": reason,
            "detail": detail,
        })

    def illegal_details(real: dict, submitted: dict, result) -> tuple[str, str]:
        """(event detail, prompt detail) for an engine rejection. An engine
        reason carried on `action_vetoed` wins over the generic text. The
        reason names kinds, so an anonymous run keeps the generic text, and
        its event detail names the action by the label the agent submitted,
        never the real action id (the harness shows the event detail to the
        agent too)."""
        veto_reason = next(
            (e.get("reason") for e in result.events
             if e.get("type") == "action_vetoed" and isinstance(e.get("reason"), str)
             and e.get("reason")),
            None,
        )
        if (veto_reason is not None and not anon and not no_rules
                and not randomized_symbols and not opaque):
            return veto_reason, veto_reason
        if anon:
            return f"{submitted.get('action')} is not legal in this state", "not legal in this state"
        detail = f"{submitted.get('action')} is not legal in this state"
        return detail, detail

    def resolve(action_input: dict) -> tuple[dict | None, str | None, dict | None]:
        """Turn one submitted action into (real_action, schema_error, params).

        Handles both anonymisation schemes and then validates the parameters
        against game.json, so nothing malformed reaches the engine.
        """
        submitted_id = action_input.get("action")
        if not isinstance(submitted_id, str):
            return None, f'"action" must be a string, got {submitted_id!r}', None
        if schema_anon:
            real = resolve_anon_action(anon_action_table, action_input)
            if real is None:
                return None, f"unknown anonymous action or parameter: {action_input!r}", None
        elif action_labels is not None:
            if action_input.keys() != {"action"}:
                return None, "concrete action labels take no parameters", None
            real = action_labels.get(submitted_id)
            if real is None:
                return None, f"unknown action label {submitted_id!r}", None
        elif opaque:
            # Validated in the aliased schema, so no error names a real one.
            submitted = {k: v for k, v in action_input.items()
                         if k not in ("action", "memory", "explanation")}
            err = _validate_params(prompt_game, submitted_id, submitted)
            if err is not None:
                return None, err, None
            real = opaque.resolve({"action": submitted_id, **submitted})
        else:
            real = {k: v for k, v in action_input.items()
                    if k not in ("memory", "explanation")}

        params = {k: v for k, v in real.items() if k != "action"}
        err = _validate_params(game_def, real["action"], params)
        if err is not None:
            return None, ("invalid anonymous action parameters" if anon else err), None
        return real, None, params

    def gate(action_input: dict) -> str | None:
        """Refusals of the explain and min-moves modes, as a schema error text.

        Checked before anything is executed, so a refusal never costs a move.
        """
        if explain_mode:
            explanation = action_input.get("explanation")
            if not (isinstance(explanation, str) and explanation.strip()):
                return 'every action needs a non-empty "explanation" string'
        if (action_input.get("action") == "give_up" and min_moves_give_up > 0
                and engine.state.action_count < min_moves_give_up):
            return (f"give_up is refused until you have made at least "
                    f"{min_moves_give_up} moves in this attempt "
                    f"(made so far: {engine.state.action_count})")
        return None

    def apply_action(real, params):
        if action_labels is not None and not concrete_move_available(game_def, engine, real):
            return TurnResult(accepted=False, events=[], is_won=False, is_lost=False)
        return engine.execute_turn(real["action"], params)

    # ── Initial state ─────────────────────────────────────────────────────────
    emit_state()

    # ── Main loop ─────────────────────────────────────────────────────────────
    for raw_line in sys.stdin:
        trimmed = raw_line.strip()
        if not trimmed:
            continue
        try:
            inp: dict = json.loads(trimmed)
        except json.JSONDecodeError:
            print(f"Bad JSON from orchestrator: {trimmed}", file=sys.stderr)
            continue

        mem_update = inp.get("memory")
        if mem_update is not None:
            memory = mem_update

        # ── single mode ───────────────────────────────────────────────────────
        if mode == "single":
            action_id: str | None = inp.get("action")
            if action_id is None:
                print(f'Missing "action" field: {trimmed}', file=sys.stderr)
                continue

            gate_error = gate(inp)
            if gate_error is not None:
                reject(inp, "schema", gate_error)
                if consecutive_schema >= _MAX_CONSECUTIVE_SCHEMA:
                    _out(lost_event(_REASON_SCHEMA))
                    break
                emit_state()
                continue

            if action_id == "give_up":
                consecutive_schema = consecutive_illegal = 0
                trace_action(inp, "give_up")
                if single_attempt or (args.give_up_uses_attempt and attempt_number >= max_attempts):
                    _out(lost_event(_REASON_GIVE_UP))
                    break
                give_up_count += 1
                total_now = total_game_actions + give_up_count
                do_reset(reason="voluntary")
                if total_now >= limit_total:
                    _out(lost_event(_REASON_TOTAL_BUDGET))
                    break
                emit_state()
                continue

            if observation_interval > 1:
                submitted_actions.append({k: v for k, v in inp.items() if k != "memory"})
            else:
                prev_board_text = render_board(
                    engine.state, prompt_game, include_legend=False,
                    kind_symbol_overrides=kind_symbol_overrides,
                    level_def=prompt_level,
                    randomized_symbols=randomized_symbols,
                )
                prev_inventory = engine.state.avatar.item if engine.state.avatar.enabled else None
                prev_status = status_fingerprint(prompt_game, prompt_level, engine.state)

            real, schema_error, game_params = resolve(
                {k: v for k, v in inp.items() if k != "memory"}
            )
            if schema_error is not None:
                reject(inp, "schema", schema_error)
                if consecutive_schema >= _MAX_CONSECUTIVE_SCHEMA:
                    _out(lost_event(_REASON_SCHEMA))
                    break
                emit_state()
                continue

            result = apply_action(real, game_params)

            if not result.accepted:
                reject(inp, "illegal", *illegal_details(real, inp, result))
                if consecutive_illegal >= _MAX_CONSECUTIVE_ILLEGAL:
                    _out(lost_event(_REASON_ILLEGAL))
                    break
                emit_state()
                continue

            if observation_interval > 1:
                submission_outcomes.append("accepted")
            consecutive_schema = consecutive_illegal = 0
            last_action = real
            last_action_label = (json.dumps({k: v for k, v in inp.items() if k != "memory"}, sort_keys=True)
                                 if schema_anon else action_id)
            last_rejected = None
            total_game_actions += 1
            total_now = total_game_actions + give_up_count
            record_state()
            trace_accepted(inp, result)

            if engine.is_won:
                _out(won_event())
                break
            if engine.is_lost:
                loss_reason = engine_loss_reason(result)
                if end_attempt("lost", loss_reason):
                    _out(lost_event(loss_reason))
                    break
            elif engine.state.action_count >= limit_per_attempt:
                if end_attempt("limit"):
                    _out(lost_event(_REASON_HARNESS_CAP))
                    break
            if total_now >= limit_total:
                _out(lost_event(_REASON_TOTAL_BUDGET))
                break
            emit_state()
            continue

        # ── multi-action modes ────────────────────────────────────────────────
        actions = _extract_action_list(
            inp,
            max_allowed=(
                step_size if mode == "fixed-n" else (max_n if mode == "flex-n" else None)
            ),
        )

        if not actions:
            print(f"No valid actions found in input: {trimmed}", file=sys.stderr)
            continue

        outer_break = False
        for action_input in actions:
            action_id = action_input.get("action")
            if action_id is None:
                continue

            gate_error = gate(action_input)
            if gate_error is not None:
                reject(action_input, "schema", gate_error)
                if consecutive_schema >= _MAX_CONSECUTIVE_SCHEMA:
                    _out(lost_event(_REASON_SCHEMA))
                    outer_break = True
                break

            if action_id == "give_up":
                consecutive_schema = consecutive_illegal = 0
                trace_action(action_input, "give_up")
                if (mode == "full" or single_attempt
                    or (args.give_up_uses_attempt and attempt_number >= max_attempts)):
                    _out(lost_event(_REASON_GIVE_UP))
                    outer_break = True
                else:
                    give_up_count += 1
                    total_now = total_game_actions + give_up_count
                    do_reset(reason="voluntary")
                    if total_now >= limit_total:
                        _out(lost_event(_REASON_TOTAL_BUDGET))
                        outer_break = True
                break

            prev_board_text = render_board(
                engine.state, prompt_game, include_legend=False,
                kind_symbol_overrides=kind_symbol_overrides,
                level_def=prompt_level,
                randomized_symbols=randomized_symbols,
            )
            prev_inventory = engine.state.avatar.item if engine.state.avatar.enabled else None
            prev_status = status_fingerprint(prompt_game, prompt_level, engine.state)

            real, schema_error, game_params = resolve(
                {k: v for k, v in action_input.items() if k != "memory"}
            )
            if schema_error is not None:
                reject(action_input, "schema", schema_error)
                if consecutive_schema >= _MAX_CONSECUTIVE_SCHEMA:
                    _out(lost_event(_REASON_SCHEMA))
                    outer_break = True
                break

            result = apply_action(real, game_params)

            if not result.accepted:
                reject(action_input, "illegal", *illegal_details(real, action_input, result))
                if consecutive_illegal >= _MAX_CONSECUTIVE_ILLEGAL:
                    _out(lost_event(_REASON_ILLEGAL))
                    outer_break = True
                break

            consecutive_schema = consecutive_illegal = 0
            last_action = real
            last_action_label = (json.dumps({k: v for k, v in action_input.items() if k != "memory"}, sort_keys=True)
                                 if schema_anon else action_id)
            last_rejected = None
            total_game_actions += 1
            total_now = total_game_actions + give_up_count
            record_state()
            trace_accepted(action_input, result)

            if engine.is_won:
                _out(won_event())
                outer_break = True
                break
            if engine.is_lost:
                loss_reason = engine_loss_reason(result)
                if end_attempt("lost", loss_reason):
                    _out(lost_event(loss_reason))
                    outer_break = True
                    break
                if total_now >= limit_total:
                    _out(lost_event(_REASON_TOTAL_BUDGET))
                    outer_break = True
                break

            if mode != "full" and engine.state.action_count >= limit_per_attempt:
                if end_attempt("limit"):
                    _out(lost_event(_REASON_HARNESS_CAP))
                    outer_break = True
                    break
                if total_now >= limit_total:
                    _out(lost_event(_REASON_TOTAL_BUDGET))
                    outer_break = True
                break

            if total_now >= limit_total:
                _out(lost_event(_REASON_TOTAL_BUDGET))
                outer_break = True
                break

        if outer_break:
            break

        if mode == "full":
            _out(lost_event(_REASON_PLAN_ENDED))
            break

        emit_state()


def _extract_action_list(inp: dict, max_allowed: int | None) -> list[dict]:
    raw: list | None = None
    if "actions" in inp:
        raw = inp["actions"]
    elif "action" in inp:
        raw = [inp]
    if not raw:
        return []
    actions = [a for a in raw if isinstance(a, dict) and "action" in a]
    if max_allowed is not None:
        actions = actions[:max_allowed]
    return actions


if __name__ == "__main__":
    main()
