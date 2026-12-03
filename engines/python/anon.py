"""Anonymous-mode helpers — Python port of agent.dart buildAnonKindToLabel / buildAnonReverseMap."""
from __future__ import annotations
import hashlib
import json
import random
from .action_enum import enumerate_action_space
from typing import Any


# One character per label, so an anonymous grid stays aligned however many
# kinds a pack has: A-Z, then a-z, then digits, then a few printable symbols
# that no grid, legend or stacked-cell syntax uses ('.', '?', '@', '·', '=',
# '+', '(', ')', ',', ':' and the multi-cell glyphs are all avoided).
_ANON_ALPHABET = (
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "abcdefghijklmnopqrstuvwxyz"
    "0123456789"
    "!$%&*<>^~"
)


def field_alias(name: str, prefix: str = "p") -> str:
    """Opaque, deterministic names shared by the board and target renderers in both engines."""
    return prefix + hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]


def anonymous_value(value):
    if isinstance(value, str):
        return field_alias(value, "v")
    if isinstance(value, list):
        return [anonymous_value(item) for item in value]
    if isinstance(value, dict):
        return {field_alias(key): anonymous_value(item) for key, item in value.items()}
    return value


def _anon_index_to_label(i: int) -> str:
    if i < len(_ANON_ALPHABET):
        return _ANON_ALPHABET[i]
    # Beyond the alphabet: Greek capitals (still one narrow character).
    return chr(0x391 + i - len(_ANON_ALPHABET))


def build_anon_kind_to_label(game_def) -> dict[str, str]:
    """Sort entity kind IDs alphabetically and assign A, B, C, … labels.

    Kinds whose public symbol is '.' or ' ' are excluded (they keep their
    original symbol so the board stays readable). Kinds that share a public
    observation symbol (see GameDef.observation_kind) share one label, so
    anonymous mode conceals exactly what named mode conceals.
    """
    sorted_kinds = sorted(game_def.entity_kinds.keys())
    result: dict[str, str] = {}
    group_labels: dict[str, str] = {}
    label_index = 0
    for kind_id in sorted_kinds:
        sym = game_def.public_symbol(kind_id) or ""
        if sym in (".", " "):
            continue
        group = game_def.observation_kind(kind_id)
        label = group_labels.get(group)
        if label is None:
            label = _anon_index_to_label(label_index)
            label_index += 1
            group_labels[group] = label
        result[kind_id] = label
    return result


def build_anon_reverse_map(valid_actions: list[dict[str, Any]]) -> dict[str, dict]:
    """Number a supplied action space in deterministic JSON order."""
    sorted_actions = sorted(valid_actions, key=lambda a: json.dumps(a, sort_keys=True))
    return {f"a{i + 1}": a for i, a in enumerate(sorted_actions)}


def stable_action_labels(game_def, state) -> dict[str, dict]:
    """Include every concrete move, even ones unlocked later in an episode."""
    return build_anon_reverse_map(enumerate_action_space(game_def, state))


def build_random_board_symbols(game_def, seed: int | str) -> dict[str, str]:
    """Shuffle public kind identities, preserving blanks and observation groups."""
    original_symbols = {
        symbol
        for kind in game_def.entity_kinds.values()
        for symbol in (kind.get("symbol"), kind.get("observationSymbol"))
    }
    original_symbols.add("N")  # Renderer glyph for parameterized kinds.
    groups = sorted({
        game_def.observation_kind(kind)
        for kind in game_def.entity_kinds
        if game_def.public_symbol(kind) not in {".", " ", "·"}
    })
    # Separate the board alphabet from the original symbols used by the guide.
    letters = _ANON_ALPHABET[:52]
    alphabet = [symbol for symbol in letters if symbol not in original_symbols]
    if len(alphabet) < len(groups):
        alphabet.extend(
            symbol for symbol in "ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩαβγδεζηθικλμνξοπρστυφχψω"
            if symbol not in original_symbols
        )
    index = 0
    while len(alphabet) < len(groups):
        symbol = chr(0x410 + index)
        if symbol not in original_symbols:
            alphabet.append(symbol)
        index += 1
    random.Random(seed).shuffle(alphabet)
    aliases = dict(zip(groups, alphabet))
    return {
        kind: aliases[game_def.observation_kind(kind)]
        for kind in game_def.entity_kinds
        if game_def.observation_kind(kind) in aliases
    }


def build_anon_action_shapes(game_def, rng: random.Random | None = None) -> tuple[list[dict], dict[str, dict]]:
    """Anonymise the action *schema*, not the legal-move list.

    Returns ``(shapes, table)``:

      shapes — game.json's `actions` with ids aliased to a1, a2, …, parameter
               names to p1, p2, … and enumerated values to v1, v2, …, in the
               same shape build_rules() consumes.
      table  — alias → {"action", "params": {alias: {"name", "values"}}}, used
               to translate an agent's anonymous action back to a real one.

    Derived from game.json alone, so the mapping is stable for the whole run
    and can be published without disclosing the list of currently legal moves.

    Ordering is alphabetical at every level, so the mapping is deterministic
    for a given pack. Pass `rng` to shuffle every level instead.
    """
    def ordered(items, key=None) -> list:
        items = sorted(items, key=key)
        if rng is not None:
            rng.shuffle(items)
        return items

    shapes: list[dict] = []
    table: dict[str, dict] = {}

    for a_idx, action in enumerate(ordered(game_def.actions, key=lambda a: a["id"])):
        alias = f"a{a_idx + 1}"
        params: dict = action.get("params") or {}
        shape_params: dict[str, dict] = {}
        table_params: dict[str, dict] = {}

        for p_idx, name in enumerate(ordered(params.keys())):
            spec = params[name]
            p_alias = f"p{p_idx + 1}"
            new_spec: dict[str, Any] = {}
            if "type" in spec:
                # The type is mechanical, not semantic: an agent cannot form a
                # position without knowing it is an [x, y] pair.
                new_spec["type"] = spec["type"]
            values = spec.get("values")
            if values:
                value_alias = {f"v{v_idx + 1}": v for v_idx, v in enumerate(ordered(values, key=str))}
                new_spec["values"] = list(value_alias.keys())
                table_params[p_alias] = {"name": name, "values": value_alias}
            else:
                table_params[p_alias] = {"name": name, "values": None}
            shape_params[p_alias] = new_spec

        shapes.append({"id": alias, "params": shape_params})
        table[alias] = {"action": action["id"], "params": table_params}

    return shapes, table


def resolve_anon_action(table: dict[str, dict], submitted: dict) -> dict | None:
    """Translate one anonymous action dict into its real form.

    Returns None when the alias is unknown, a parameter alias is unknown, or an
    enumerated value alias is unknown — all of which are schema errors the
    caller should report as such rather than silently pass to the engine.
    """
    entry = table.get(submitted.get("action"))
    if entry is None:
        return None

    real: dict[str, Any] = {"action": entry["action"]}
    if submitted.keys() - {"action"} != entry["params"].keys():
        return None
    for key, value in submitted.items():
        if key == "action":
            continue
        param = entry["params"].get(key)
        if param is None:
            return None
        if param["values"] is not None:
            if not isinstance(value, str) or value not in param["values"]:
                return None
            real[param["name"]] = param["values"][value]
        else:
            real[param["name"]] = value
    return real
