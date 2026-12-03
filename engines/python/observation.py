"""Observation builder — Python port of LlmAgent.buildPrompt() in llm_agent.dart.

`build_prompt()` produces an identical prompt string to the Dart runner.
`build_observation()` wraps build_prompt and returns the full observation dict
used by runner.py.
"""
from __future__ import annotations
import json
import re
from typing import Any

from .text_renderer import render as render_board
from .goal_renderer import render_goals
from .action_enum import enumerate_actions
from .anon import anonymous_value, build_anon_kind_to_label, stable_action_labels
from .gold_path import gold_path_length
from ._models import Pos


_IMAGE_BOARD_NOTE = (
    "(See the attached image of the current board. Columns are numbered "
    "along the top (0..); rows are numbered down the left (0..). Use those "
    "coordinates to refer to specific cells.)"
)

# Text-mode prompts spell out the coordinate convention once; image mode
# says it in _IMAGE_BOARD_NOTE.
_COORDINATES_NOTE = (
    "Coordinates: a position [x, y] (written (x,y) under the board) is column "
    "x, row y; (0,0) is the top-left cell, x grows to the right and y grows "
    "downward."
)

# Image mode attaches only the current board, so the BOARD BEFORE slot says
# so instead of pointing at an image that is not there.
_IMAGE_PREVIOUS_NOTE = (
    "(Not shown: only the current board is attached as an image.)"
)

# What each non-sprite mark the image renderer can draw means. Keys are the
# marks board_image.render_board_image reports; only drawn marks are named.
_IMAGE_MARK_TEXT = {
    "selected": "a gold ring marks the selected piece",
    "overlay": "an amber frame marks the overlay region (the cells your "
               "selection-based actions operate on)",
    "hidden": "a small boxed inset in a cell's lower-left corner shows an "
              "item lying underneath what is drawn on top of it",
}


def _image_marks_sentence(marks) -> str:
    parts = [_IMAGE_MARK_TEXT[m] for m in _IMAGE_MARK_TEXT if m in (marks or ())]
    return ("Image marks: " + "; ".join(parts) + ".") if parts else ""


# ── No-rules mode ───────────────────────────────────────────────────────────
# The real board, symbols, kind names and action names, but none of the
# pack's rule text: no manifest description, no kind descriptions, no
# goalDescriptions prose, and no explanatory prose in system status headers.
# Sits between named mode (everything) and anonymous mode (aliases, nothing).

_NO_RULES_DESCRIPTION = (
    "\nThe rules of this game are not given. The board, its symbols and "
    "names, and the actions are shown; discover what they do by observation "
    "and experimentation.\n"
)

# A system status block is a "Header (rule prose):" line followed by
# unindented "(x,y): ..." rows; the prose states a rule. Prompt-format
# headers ("CURRENT BOARD (...)", "ACTION FORMATS (...)", the indented
# "Stacked cells" rows) never match the lookahead and are kept.
_STATUS_HEADER_RE = re.compile(
    r"^([A-Z][^()\n:]*?) \([^\n]*\):$(?=\n\(-?\d+,-?\d+\))", re.MULTILINE)


def rules_free_game_def(game_def):
    """A shallow copy of `game_def` with every piece of rule prose removed.

    Only the prompt sees the copy; the engine keeps the real definition.
    """
    stripped = object.__new__(type(game_def))
    stripped.__dict__ = game_def.__dict__.copy()
    stripped.description = ""
    stripped.goal_descriptions = {}
    stripped.entity_kinds = {
        kind_id: {k: v for k, v in kind.items() if k != "description"}
        for kind_id, kind in game_def.entity_kinds.items()
    }
    return stripped


def strip_status_prose(text: str) -> str:
    """`Switches (a plate is pressed while ...):` -> `Switches:`."""
    return _STATUS_HEADER_RE.sub(lambda m: f"{m.group(1)}:", text)


def build_prompt(
    game_def,
    level_def: dict,
    state,
    *,
    attempt_number: int = 1,
    total_actions: int = 0,
    last_action: dict | None = None,
    previous_board_text: str | None = None,
    previous_inventory: str | None = None,
    previous_status: str | None = None,
    anonymize: bool = False,
    kind_symbol_overrides: dict[str, str] | None = None,
    inference_mode: str = "single",
    step_size: int = 3,
    max_n: int | None = None,
    memory: str = "",
    text_board: bool = True,
    attach_image: bool = False,
    valid_actions: list[dict[str, Any]] | None = None,
    previous_attempt: str | None = None,
    rejected_action: dict | None = None,
    rejection_detail: str | None = None,
    image_marks: list[str] | None = None,
    last_action_label: str | None = None,
    no_rules: bool = False,
    observation_interval: int = 1,
    observation_actions: tuple[dict, ...] = (),
    observation_outcomes: tuple[str, ...] = (),
    board_legend: str = "normal",
    opaque=None,
    explain: bool = False,
    min_moves_before_give_up: int = 0,
    action_labels: dict[str, dict] | None = None,
    action_shapes: list[dict] | None = None,
) -> str:
    """Build the full LLM prompt string matching the Dart runner output.

    explain: require an "explanation" field on every action object (the
    runner rejects actions without one). Python runner only.
    min_moves_before_give_up: when > 0, drop the "give up early" advice and
    say that give_up is refused until that many moves were made in the
    current attempt. Python runner only.

    text_board: when False, the rendered grid + legend are replaced with a
    short note pointing to the attached image. Used for input mode "image".
    attach_image: signals that an image is attached alongside the prompt.
    Combined with text_board=True (text+image mode) it adds an explicit
    "the image is the same current board" note so the model doesn't waste
    reasoning on what the image is or whether it matches the text grid.
    previous_attempt: how the previous attempt ended (e.g. "lost — move limit
    of 6 reached"); shown as `PREVIOUS ATTEMPT: ...` before `CURRENT BOARD`
    on an attempt's first prompt (only when last_action is None).
    rejected_action / rejection_detail: the most recently submitted action was
    rejected; the prompt says so and shows only the current board.
    image_marks: the marks the attached image carries (as reported by
    board_image.render_board_image); explained next to the image note.
    last_action_label: in anonymous mode, the label the agent submitted for
    last_action. Labels are numbered over the state an action was chosen in,
    so looking last_action up among the new state's labels can find a
    different label or none at all; runners pass what was submitted.
    previous_status: `status_fingerprint` of the state before last_action.
    "The board did not change." is printed only when the board text, the
    inventory and this fingerprint are all unchanged (None skips the status
    comparison).
    On hidden turns, state and total_actions describe the last observation.
    observation_actions contains submissions since the previous observation.
    observation_outcomes is populated only once the observation refreshes.
    opaque: an `OpaqueLabels`; pass its game_def and level_def, aliased
    actions, and no other label mode. Python-only, like no_rules.
    """
    if opaque is not None:
        if anonymize or no_rules or board_legend != "normal" or not text_board or attach_image:
            raise ValueError("opaque labels need a rules-given text observation")
        # The model's own words are never relabelled or checked for leaks.
        own_words: dict[str, str] = {}
        if memory:
            own_words["\ue000"] = memory
            memory = "\ue000"
        if rejected_action is not None:
            own_words['{"action": "\\ue001"}'] = json.dumps(
                {k: v for k, v in rejected_action.items() if k != "memory"}, sort_keys=True)
            rejected_action = {"action": "\ue001"}
            # Names only aliased labels, but may quote a label the model made up.
            own_words["\ue002"] = rejection_detail or "not legal in this state"
            rejection_detail = "\ue002"
    hidden = bool(observation_actions) and not observation_outcomes
    randomized_symbols = board_legend != "normal"
    if valid_actions is None:
        valid_actions = enumerate_actions(game_def, state)
    if no_rules:
        if anonymize:
            raise ValueError("no_rules and anonymize are separate modes")
        # Python-only mode: the Dart runner has no equivalent, so prompt
        # parity is only defined for the other modes.
        game_def = rules_free_game_def(game_def)

    # ── Anon maps ────────────────────────────────────────────────────────────
    kind_to_label: dict[str, str] = {}
    action_forward: dict[str, str] = {}
    if anonymize:
        kind_to_label = build_anon_kind_to_label(game_def)
        kind_symbol_overrides = kind_to_label
        if action_shapes is None:
            if action_labels is None:
                action_labels = stable_action_labels(game_def, state)
            action_forward = {json.dumps(action, sort_keys=True): alias
                              for alias, action in action_labels.items()}

    # ── Board unchanged? (compared before any image-mode substitution) ────────
    board_unchanged = False
    if last_action is not None and rejected_action is None and previous_board_text is not None:
        # Same render inputs as the caller's previous_board_text (runner.py
        # passes level_def), so a system status block that renders in both
        # never makes an unchanged board look changed.
        current_bare = render_board(
            state, game_def, include_legend=False,
            kind_symbol_overrides=kind_symbol_overrides,
            level_def=level_def,
            randomized_symbols=randomized_symbols,
        )
        current_inv = state.avatar.item if state.avatar.enabled else None
        board_unchanged = (
            current_bare == previous_board_text
            and current_inv == previous_inventory
            and (previous_status is None
                 or previous_status == status_fingerprint(game_def, level_def, state))
        )

    # ── Board text (current) ──────────────────────────────────────────────────
    marks_sentence = _image_marks_sentence(image_marks) if attach_image else ""
    if text_board:
        board_text = render_board(
            state,
            game_def,
            include_legend=not randomized_symbols,
            kind_symbol_overrides=kind_symbol_overrides,
            level_def=level_def,
            randomized_symbols=randomized_symbols,
        )
    else:
        board_text = (
            _IMAGE_BOARD_NOTE.replace("current board", "last observed board")
            if hidden else _IMAGE_BOARD_NOTE
        )
        if marks_sentence:
            board_text += "\n" + marks_sentence
        if previous_board_text is not None:
            previous_board_text = _IMAGE_PREVIOUS_NOTE

    # ── Goals ─────────────────────────────────────────────────────────────────
    goal_descriptions = render_goals(
        level_def, state, game_def, anonymize=anonymize, kind_to_label=kind_to_label
    )

    # ── Actions desc ──────────────────────────────────────────────────────────
    if action_shapes is not None:
        actions_desc = ""
    elif anonymize:
        actions_desc = ", ".join(
            '{"action": "' + (action_forward.get(json.dumps(a, sort_keys=True), "?")) + '"}'
            for a in valid_actions
        )
    else:
        actions_desc = ", ".join(json.dumps(a, sort_keys=True) for a in valid_actions)

    # ── Inventory / moves ─────────────────────────────────────────────────────
    inv = state.avatar.item if state.avatar.enabled else None
    # The inventory holds a kind id; an anonymous prompt shows its alias, as
    # the board and legend do, so the raw kind name never leaks.
    def _shown_item(item):
        if randomized_symbols:
            return (kind_symbol_overrides or {}).get(item, "?")
        return kind_to_label.get(item, "?") if anonymize else item

    inventory_line = f"\nInventory: {_shown_item(inv)}" if inv is not None else ""

    moves_line = status_lines(
        game_def, level_def, state,
        anonymize=anonymize,
        kind_to_label=kind_symbol_overrides if randomized_symbols else kind_to_label,
    )

    memory_section = (
        f"\nMEMORY FROM PREVIOUS ACTION:\n{memory}\n" if memory else ""
    )

    prev_inventory_line = (
        f"\nInventory: {_shown_item(previous_inventory)}"
        if previous_inventory is not None else ""
    )

    # ── Last action label ─────────────────────────────────────────────────────
    last_action_shown = ""
    if last_action is not None:
        if action_shapes is not None:
            last_action_shown = last_action_label or "?"
        elif anonymize:
            label = last_action_label or action_forward.get(
                json.dumps(last_action, sort_keys=True), "?")
            last_action_shown = '{"action": "' + label + '"}'
        else:
            last_action_shown = json.dumps(last_action, sort_keys=True)

    # ── Last action section ───────────────────────────────────────────────────
    submitted = [json.dumps(action, sort_keys=True) for action in observation_actions]
    if hidden:
        action_lines = "\n".join(submitted)
        last_action_section = (
            f"LAST OBSERVED BOARD:\n{board_text}{inventory_line}{moves_line}\n\n"
            f"ACTIONS SUBMITTED SINCE THAT OBSERVATION (outcomes hidden):\n{action_lines}"
        )
    elif observation_outcomes:
        action_lines = "\n".join(
            f"{action} — {outcome}" for action, outcome in zip(submitted, observation_outcomes)
        )
        last_action_section = (
            f"ACTIONS SUBMITTED SINCE THE PREVIOUS OBSERVATION:\n{action_lines}\n\n"
            f"CURRENT BOARD (observation updated):\n{board_text}{inventory_line}{moves_line}"
        )
    elif rejected_action is not None:
        # The action exactly as submitted (an anonymous label in anon mode).
        rejected_label = json.dumps(
            {k: v for k, v in rejected_action.items() if k != "memory"},
            sort_keys=True,
        )
        last_action_section = (
            f"LAST ACTION: {rejected_label} — REJECTED ({rejection_detail or 'not legal in this state'}); "
            f"no action was spent, the board is unchanged.\n"
            f"CURRENT BOARD:\n"
            f"{board_text}{inventory_line}{moves_line}"
        )
    elif last_action is not None:
        inv_changed_line = (
            "If your inventory changed, note what was gained or lost.\n"
            if (inv is not None or previous_inventory is not None)
            else ""
        )
        unchanged_line = (
            "\nThe board did not change."
            if board_unchanged else ""
        )
        compare_line = (
            "Compare the two boards to understand exactly what your last action did "
            "(tiles removed, pushed, merged, etc.).\n"
            if text_board else
            "Compare the current board with your notes on the previous one to understand "
            "exactly what your last action did (tiles removed, pushed, merged, etc.).\n"
        )
        last_action_section = (
            f"LAST ACTION: {last_action_shown}\n"
            f"BOARD BEFORE:\n"
            f"{previous_board_text}{prev_inventory_line}\n"
            f"\n"
            f"BOARD AFTER (current):\n"
            f"{board_text}{inventory_line}{moves_line}{unchanged_line}\n"
            f"\n"
            f"{compare_line}"
            f"{inv_changed_line}"
            f"Update your memory with any new observations about game mechanics or level layout.\n"
            f"Memory is your only way to retain knowledge across actions."
        )
    else:
        previous_attempt_line = (
            f"PREVIOUS ATTEMPT: {previous_attempt}\n" if previous_attempt else ""
        )
        last_action_section = (
            f"{previous_attempt_line}"
            f"CURRENT BOARD (first move of this attempt):\n"
            f"{board_text}{inventory_line}{moves_line}"
        )

    # ── Header ────────────────────────────────────────────────────────────────
    title_line = (
        "You are playing a grid puzzle."
        if anonymize or no_rules or (opaque is not None and opaque.opaque)
        else f'You are playing a grid puzzle called "{game_def.title}".'
    )
    if anonymize:
        description_section = (
            "\n2D grid game. Entities and rules unknown — "
            "discover by observation and experimentation.\n"
        )
    elif no_rules:
        description_section = _NO_RULES_DESCRIPTION
    elif game_def.description:
        description_section = f"\n{game_def.description}\n"
    else:
        description_section = ""
    if randomized_symbols:
        description_section += _randomized_board_guide(
            game_def, kind_symbol_overrides or {}, show_legend=board_legend == "shown"
        )

    guide = level_def.get("guide") or ""
    guide_section = (f"\nCURRENT LEVEL GUIDE:\n{guide}\n"
                     if guide and game_def.ui_show_guide and not anonymize else "")

    # In text+image mode we explicitly anchor the image to the current board
    # so the model doesn't speculate about what the attachment depicts. (Pure
    # image mode already substitutes the board section with a note that
    # references the image.)
    image_note = (
        f"\nThe attached image is a sprite rendering of the {'last observed' if hidden else 'current'} board "
        "(same state as the text grid above).\n"
        + (marks_sentence + "\n" if marks_sentence else "")
        if (text_board and attach_image) else ""
    )

    if min_moves_before_give_up > 0:
        give_up_advice = "Minimize total actions."
        give_up_condition = (
            f" (refused until you have made at least {min_moves_before_give_up} "
            f"moves in the current attempt; a refused give_up costs nothing)"
        )
    else:
        give_up_advice = "Minimize total actions — give up early if stuck rather than wasting moves."
        give_up_condition = ""

    cadence = (
        f"An updated board is shown after every {observation_interval} submitted actions. "
        "Between updates, use the last observed board and your submitted actions to choose the next action.\n"
        if observation_interval > 1 else ""
    )
    available_actions = "" if hidden or action_shapes is not None else f"AVAILABLE ACTIONS:\n{actions_desc}\n"
    total_label = "Actions at last observation" if hidden else "Total actions across all attempts"
    formats = ""
    if action_shapes is not None or not anonymize:
        formats = _action_formats(game_def.actions if action_shapes is None else action_shapes,
                                  show_available=not hidden and action_shapes is None)
    header = (
        f"{title_line}\n"
        f"{give_up_advice}\n"
        f"Attempt {attempt_number} | {total_label}: {total_actions}\n"
        f"{cadence}"
        f"{description_section}{guide_section}{memory_section}\n"
        f"GOAL: {goal_descriptions}\n"
        f"{last_action_section}{image_note}\n"
        f"\n"
        f"{formats}"
        f"{available_actions}"
        f'{{"action": "give_up"}} — reset and start a fresh attempt{give_up_condition}'
    )

    # ── Examples ──────────────────────────────────────────────────────────────
    if anonymize and action_shapes is None:
        offered = [action_forward[json.dumps(action, sort_keys=True)] for action in valid_actions]
        ex1 = json.dumps({"action": offered[0] if offered else "give_up"})
        ex2 = json.dumps({"action": offered[-1] if offered else "give_up"})
    else:
        ex1, ex2 = _format_examples(game_def.actions if action_shapes is None else action_shapes)

    tail = _prompt_tail(inference_mode, step_size, max_n, ex1=ex1, ex2=ex2, explain=explain)
    coordinates = f"{_COORDINATES_NOTE}\n" if text_board else ""

    prompt = f"{header}\n\n{coordinates}{tail}"
    if opaque is not None:
        prompt = opaque.finish_prompt(prompt)
        for mark, words in own_words.items():
            prompt = prompt.replace(mark, words, 1)
        return prompt
    return strip_status_prose(prompt) if no_rules else prompt


def _randomized_board_guide(game_def, aliases: dict[str, str], *, show_legend: bool) -> str:
    guide = {}
    legend = {}
    for kind in game_def.entity_kinds:
        public_kind = game_def.observation_kind(kind)
        name = game_def.observation_name(public_kind)
        description = game_def.observation_description(public_kind)
        guide[public_kind] = f"{name} — {description}" if description else name
        if kind in aliases:
            legend[aliases[kind]] = name

    instructions = (
        "\nBoard symbols are randomized and stay fixed throughout this level and its retries. "
        "@ is the avatar, and . denotes blank cells. The guide and goal use their original "
        "names or symbols, which are separate from the randomized board symbols.\n"
    )
    kinds = "\n".join(f"- {line}" for line in sorted(guide.values(), key=str.casefold))
    guide_text = f"PIECE GUIDE:\n{kinds}\n"
    if show_legend:
        mappings = "\n".join(f"{symbol} = {name}" for symbol, name in sorted(legend.items()))
        guide_text += f"BOARD LEGEND:\n{mappings}\n"
    return instructions + guide_text


def _action_formats(actions, *, show_available: bool = True) -> str:
    """Every action type the game declares, with its JSON shape.

    AVAILABLE ACTIONS lists only what is legal and effectful right now, so an
    action that needs a precondition (e.g. standing next to its target) would
    otherwise be invisible until that moment, and a full-mode plan could never
    name it. In schema mode the caller supplies anonymous action definitions.
    """
    lines = []
    for action_def in actions:
        parts = [f'"action": {json.dumps(action_def["id"])}']
        for name, param in (action_def.get("params") or {}).items():
            if param.get("values"):
                shape = " | ".join(json.dumps(v) for v in param["values"])
            elif param.get("type") == "position":
                shape = "[x, y]"
            else:
                shape = f"<{param.get('type')}>"
            parts.append(f"{json.dumps(name)}: {shape}")
        lines.append("{" + ", ".join(parts) + "}")
    heading = (
        "ACTION FORMATS (every action type in this game; one not under "
        "AVAILABLE ACTIONS would have no effect in the current state):"
        if show_available else "ACTION FORMATS (current legality is hidden):"
    )
    return heading + "\n" + "\n".join(lines) + "\n\n"


def _example_action(action_def: dict, last_value: bool = False) -> dict:
    action = {"action": action_def["id"]}
    for name, param in (action_def.get("params") or {}).items():
        if param.get("values"):
            action[name] = param["values"][-1 if last_value else 0]
        elif param.get("type") == "position":
            action[name] = [0, 0]
        else:
            action[name] = 0
    return action


def _format_examples(actions) -> tuple[str, str]:
    """Two format examples built from the declared action types only.

    They used to be the first and last *currently valid* actions, which made
    the examples a state-dependent hint (with a single legal cut, the prompt
    printed that very cut as an "example"). Built from the game definition,
    they are identical on every turn: the first action type with its first
    value, and the last action type (or the first type with its last value
    when the game declares only one).
    """
    if not actions:
        return '{"action": "..."}', '{"action": "..."}'
    first = _example_action(actions[0])
    second = (_example_action(actions[-1]) if len(actions) > 1
              else _example_action(actions[0], last_value=True))
    return json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True)


def _max_actions_limit(level_def: dict) -> int | None:
    """Limit of the level's first `max_actions` lose condition, if any."""
    for condition in level_def.get("loseConditions") or []:
        if condition.get("type") != "max_actions":
            continue
        limit = (condition.get("config") or {}).get("limit")
        if isinstance(limit, int) and not isinstance(limit, bool):
            return limit
    return None


def _format_value(value) -> str:
    """Render a state variable for the status block. Integral floats print as
    integers so the text matches however the number was stored."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, str):
        return value
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def _individual_actors_config(game_def, level_def: dict) -> dict | None:
    effective = game_def.with_system_overrides(level_def.get("systemOverrides"))
    for system in effective.systems:
        if system.get("type") == "individual_actors" and system.get("enabled", True):
            return system.get("config") or {}
    return None


def status_fingerprint(game_def, level_def: dict, state) -> str:
    """The status lines that say something about the board, for deciding
    whether an action changed anything: every `status_lines` line except the
    move counter (a spent action alone is not a change). Rendered with real
    names — the anonymous labels are a bijection, so equality is the same."""
    return "\n".join(
        line for line in status_lines(game_def, level_def, state).split("\n")
        if line and not line.startswith("Moves this attempt:")
    )


def readout_lines(game_def, state, *, anonymize: bool = False) -> list[str]:
    """One `label: value` line per declared `ui.readouts` entry that has a value."""
    lines: list[str] = []
    for i, readout in enumerate(getattr(game_def, "ui_readouts", []) or [], start=1):
        variable = readout["variable"]
        if variable not in state.variables:
            continue
        value = state.variables[variable]
        blank = readout.get("blankWhen")
        if (blank is not None and not isinstance(value, bool)
                and isinstance(value, (int, float)) and value == blank):
            shown = "-"
        else:
            shown = _format_value(anonymous_value(value) if anonymize else value)
            maximum = state.variables.get(readout.get("maxVariable"))
            if type(value) in (int, float) and type(maximum) in (int, float):
                shown += f"/{_format_value(maximum)}"
        label = f"Readout {i}" if anonymize else readout.get("label", "")
        lines.append(f"{label}: {shown}")

    return lines


def status_lines(
    game_def,
    level_def: dict,
    state,
    *,
    anonymize: bool = False,
    kind_to_label: dict[str, str] | None = None,
) -> str:
    """Public status lines printed under the board, each prefixed by a newline.

    In order: the move counter (`k of N allowed` when the level has a
    `max_actions` lose condition; the bare count when it has other lose
    conditions only; nothing otherwise), the `individual_actors` selection and
    per-actor budgets when that system is enabled for the level, then every
    `ui.readouts` entry the pack declares. No other variable is printed.
    """
    def name_of(kind: str) -> str:
        if anonymize or kind_to_label:
            return (kind_to_label or {}).get(kind, "?")
        return game_def.observation_name(kind)

    lines: list[str] = []
    config = _individual_actors_config(game_def, level_def)
    # A turn that only selects a piece is not charged (action_count skips
    # it), so say so wherever pieces are selected.
    free_tap = " (a tap that only selects is free)" if config is not None else ""
    limit = _max_actions_limit(level_def)
    if limit is not None:
        lines.append(
            f"Moves this attempt: {state.action_count} of {limit} allowed{free_tap}")
    elif level_def.get("loseConditions"):
        lines.append(f"Moves this attempt: {state.action_count}{free_tap}")

    if config is not None:
        selected_kind = state.variables.get(
            config.get("selectedVariable", "selectedActorKind"))
        raw_pos = state.variables.get(
            config.get("selectedPositionVariable", "selectedActorPosition"))
        if not selected_kind:
            lines.append("Selected: none")
        elif isinstance(raw_pos, (list, tuple)) and len(raw_pos) >= 2:
            x, y = int(raw_pos[0]), int(raw_pos[1])
            entity = state.board.get_entity(config.get("actorLayer", "actors"), Pos(x, y))
            if entity is not None and entity.kind == selected_kind:
                lines.append(f"Selected: {name_of(str(selected_kind))} at ({x},{y})")
            else:
                lines.append(
                    f"Selected: none (the piece selected at ({x},{y}) is gone or changed)")
        else:
            lines.append(f"Selected: {name_of(str(selected_kind))}")

        budgets = config.get("budgets")
        if isinstance(budgets, dict) and budgets:
            remaining = state.variables.get(
                config.get("budgetVariable", "actorMovesRemaining"))
            if not isinstance(remaining, dict):
                remaining = {}
            parts = []
            for kind, initial in budgets.items():
                value = remaining.get(kind, initial)
                parts.append(f"{name_of(str(kind))} {_format_value(value)}")
            lines.append("Moves left: " + ", ".join(parts))

    lines.extend(readout_lines(game_def, state, anonymize=anonymize))

    return "".join(f"\n{line}" for line in lines)


def _prompt_tail(
    inference_mode: str,
    step_size: int,
    max_n: int | None,
    *,
    ex1: str,
    ex2: str,
    explain: bool = False,
) -> str:
    if explain:
        return _explain_tail(inference_mode, step_size, max_n, ex1=ex1, ex2=ex2)
    ex2_mem = ex2[:-1] + ', "memory": "Useful observation about the level."}'

    if inference_mode == "fixed-n":
        return (
            f"Respond with ONLY a JSON array of up to {step_size} actions on a single line, "
            f"no explanation or surrounding text. You may output fewer if the goal is reachable in fewer steps.\n"
            f"You will receive updated board state after the batch is applied.\n"
            f'Add a "memory" field to the last action to update your notes (replaces previous memory).\n'
            f"Examples:\n"
            f"  [{ex1}, {ex2}]\n"
            f"  [{ex2_mem}]\n"
            f'  [{{"action": "give_up", "memory": "Dead end. Must try a different approach."}}]\n'
            f"\n"
            f"Choose actions most likely to reach the goal in fewest total actions (summed across attempts)."
        )
    elif inference_mode == "flex-n":
        count_line = (
            f"Respond with ONLY a JSON array of 1 to {max_n} actions on a single line, "
            "no explanation or surrounding text."
            if max_n is not None
            else "Respond with ONLY a JSON array of one or more actions on a single line, "
            "no explanation or surrounding text."
        )
        return (
            f"{count_line}\n"
            f"Each action beyond the first counts as only 0.5 toward your total action score "
            f"(e.g. outputting 3 actions = 2 effective actions). Minimize your effective total across all attempts.\n"
            f'Add a "memory" field to the last action to update your notes (replaces previous memory).\n'
            f"Examples:\n"
            f"  [{ex1}]\n"
            f"  [{ex1}, {ex2}, {ex2_mem}]\n"
            f'  [{{"action": "give_up", "memory": "Dead end. Must try a different approach."}}]\n'
            f"\n"
            f"Choose actions most likely to reach the goal in fewest effective actions (summed across attempts)."
        )
    elif inference_mode == "full":
        return (
            f"Respond with a JSON array containing every action needed to solve the level. "
            f"No further board state will be shown — plan the complete sequence now.\n"
            f'Add a "memory" field to the last action if useful.\n'
            f"Example:\n"
            f"  [{ex1}, {ex2}, {ex2_mem}]\n"
            f"\n"
            f"Output the shortest sequence you are confident will solve the level."
        )
    else:  # single
        return (
            f"Respond with ONLY a JSON object on a single line.\n"
            f'You may optionally update your persistent memory by adding a "memory" field '
            f"(replaces previous memory).\n"
            f"Examples:\n"
            f"  {ex1}\n"
            f"  {ex2_mem}\n"
            f'  {{"action": "give_up", "memory": "Dead end. Must try a different approach."}}\n'
            f"\n"
            f"Choose the action most likely to reach the goal in fewest total actions (summed across attempts)."
        )


_EXPLAIN_RULE = (
    'EXPLANATIONS REQUIRED: every action object you output, give_up included, '
    'must carry an "explanation" field: one or two sentences on why you chose '
    'this action and what you expect it to do to the board. An action without '
    'a non-empty explanation is refused and not executed (a refused action '
    'costs no move).'
)


def _with_explanation(example: str, text: str) -> str:
    return example[:-1] + f', "explanation": "{text}"}}'


def _explain_tail(
    inference_mode: str,
    step_size: int,
    max_n: int | None,
    *,
    ex1: str,
    ex2: str,
) -> str:
    """Prompt tail for explain mode: same contract, every action explained."""
    e1 = _with_explanation(ex1, "Why this action, and what I expect it to change.")
    e2 = _with_explanation(ex2, "Why this action, and what I expect it to change.")
    e2_mem = e2[:-1] + ', "memory": "Useful observation about the level."}'
    give_up = ('{"action": "give_up", "explanation": "Why this attempt cannot succeed.", '
               '"memory": "Dead end. Must try a different approach."}')
    if inference_mode == "single":
        return (
            "Respond with ONLY a JSON object on a single line.\n"
            'You may optionally update your persistent memory by adding a "memory" field '
            "(replaces previous memory).\n"
            f"{_EXPLAIN_RULE}\n"
            "Examples:\n"
            f"  {e1}\n"
            f"  {e2_mem}\n"
            f"  {give_up}\n"
            "\n"
            "Choose the action most likely to reach the goal in fewest total actions (summed across attempts)."
        )
    if inference_mode == "full":
        return (
            "Respond with a JSON array containing every action needed to solve the level. "
            "No further board state will be shown — plan the complete sequence now.\n"
            'Add a "memory" field to the last action if useful.\n'
            f"{_EXPLAIN_RULE}\n"
            "Example:\n"
            f"  [{e1}, {e2}, {e2_mem}]\n"
            "\n"
            "Output the shortest sequence you are confident will solve the level."
        )
    if inference_mode == "fixed-n":
        count_line = (f"Respond with ONLY a JSON array of up to {step_size} actions on a single line, "
                      "no text outside the JSON. You may output fewer if the goal is reachable in fewer steps.\n"
                      "You will receive updated board state after the batch is applied.")
        closing = "Choose actions most likely to reach the goal in fewest total actions (summed across attempts)."
    else:
        count_line = (
            f"Respond with ONLY a JSON array of 1 to {max_n} actions on a single line, no text outside the JSON.\n"
            if max_n is not None
            else "Respond with ONLY a JSON array of one or more actions on a single line, no text outside the JSON.\n"
        ) + ("Each action beyond the first counts as only 0.5 toward your total action score "
             "(e.g. outputting 3 actions = 2 effective actions). Minimize your effective total across all attempts.")
        closing = "Choose actions most likely to reach the goal in fewest effective actions (summed across attempts)."
    return (
        f"{count_line}\n"
        'Add a "memory" field to the last action to update your notes (replaces previous memory).\n'
        f"{_EXPLAIN_RULE}\n"
        "Examples:\n"
        f"  [{e1}]\n"
        f"  [{e1}, {e2_mem}]\n"
        f"  [{give_up}]\n"
        "\n"
        f"{closing}"
    )


def build_observation(
    game_def,
    level_def: dict,
    state,
    *,
    attempt_number: int = 1,
    total_actions: int = 0,
    last_action: dict | None = None,
    previous_board_text: str | None = None,
    previous_inventory: str | None = None,
    anonymize: bool = False,
    kind_symbol_overrides: dict[str, str] | None = None,
    inference_mode: str = "single",
    step_size: int = 3,
    max_n: int | None = None,
    memory: str = "",
) -> dict[str, Any]:
    """Build the full observation dict for runner.py.

    Returns a dict with:
      - 'prompt': the complete LLM prompt string
      - 'valid_actions': list of valid action dicts (plus give_up)
      - metadata fields matching the Dart runner's state event
    """
    if anonymize and kind_symbol_overrides is None:
        kind_symbol_overrides = build_anon_kind_to_label(game_def)

    prompt = build_prompt(
        game_def,
        level_def,
        state,
        attempt_number=attempt_number,
        total_actions=total_actions,
        last_action=last_action,
        previous_board_text=previous_board_text,
        previous_inventory=previous_inventory,
        anonymize=anonymize,
        kind_symbol_overrides=kind_symbol_overrides,
        inference_mode=inference_mode,
        step_size=step_size,
        max_n=max_n,
        memory=memory,
    )

    valid_actions = enumerate_actions(game_def, state)
    gold_path_len = gold_path_length(level_def)

    return {
        "prompt": prompt,
        "valid_actions": valid_actions,
        "gold_path_length": gold_path_len,
    }
