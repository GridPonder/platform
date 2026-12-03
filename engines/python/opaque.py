"""Opaque-labels mode: the full rules, but no meaningful names.

Named mode gives rules and names; anonymous mode gives neither; no-rules mode
gives names only. This is the fourth cell: every rule is stated, but kinds,
actions, parameters and directions carry labels with no meaning, and the rule
text is a checked rewrite that does not lean on the pack's theme.

Masking names alone is not enough, because the prose leaks ("fuse cord burns
away"). So a pack opts in with an authored `opaque_labels.json`:

  description   game description
  kinds         kind id -> description (every described kind needs one)
  goals         goal id -> goal text (every goal of the levels that are played)
  guides        level id -> level guide (levels with a shown guide)
  lose          authored lose-condition description -> rewrite
  readouts      state variable -> readout label
  props         entity parameters a system adds that no kind declares
  phrases       [regex, replacement] pairs for text the systems print
  forbidden     regexes (whole-word, case-insensitive) that must never appear

Text may use {kind:id}, {action:id}, {param:action.name},
{value:action.name.value} and {prop:name} (an entity parameter).

With `names="original"` (`--labels rewritten`) the same rewritten text is shown
with the real names, symbols and title. That is the wording control: it differs
from opaque only in the labels, and from original only in the prose.

Only the prompt sees any of this; the engine keeps the real definition. The
mode fails closed: a missing rewrite or a leaked name raises OpaqueLabelError.
"""
from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Any

from .anon import build_anon_action_shapes, build_random_board_symbols, resolve_anon_action

SPEC_FILE = "opaque_labels.json"

# Harness wording that happens to contain words some packs use as ids.
_HARNESS_TEXT = (
    "Coordinates: a position [x, y] (written (x,y) under the board) is column "
    "x, row y; (0,0) is the top-left cell, x grows to the right and y grows "
    "downward.",
    "(first move of this attempt)",
    "Moves this attempt:",
    "move limit of",
    "a JSON array of up to",
    "PREVIOUS ATTEMPT: given up",
    "give up early if stuck rather than wasting moves",
    "a refused action costs no move",
)
_ENTITY_STATE = re.compile(r"^Entity state:\n((?:  \(.*\n?)+)", re.MULTILINE)
_PLACEHOLDER = re.compile(r"\{(kind|action|param|value|prop):([^{}]+)\}")


class OpaqueLabelError(ValueError):
    pass


def _real_action_shapes(game_def) -> tuple[list[dict], dict[str, dict]]:
    table = {
        action["id"]: {"action": action["id"], "params": {
            name: {"name": name,
                   "values": {v: v for v in param["values"]} if param.get("values") else None}
            for name, param in (action.get("params") or {}).items()
        }}
        for action in game_def.actions
    }
    return game_def.actions, table


class OpaqueLabels:
    def __init__(self, game_def, level_def: dict, spec: dict, seed: int | str,
                 names: str = "opaque"):
        self._real = game_def
        self.opaque = names == "opaque"
        self._spec = spec

        rng = random.Random(f"actions:{seed}")
        shapes, self._actions = (build_anon_action_shapes(game_def, rng) if self.opaque
                                 else _real_action_shapes(game_def))
        self._to_alias = {
            entry["action"]: (alias, {
                p["name"]: (p_alias, {v: k for k, v in (p["values"] or {}).items()})
                for p_alias, p in entry["params"].items()
            })
            for alias, entry in self._actions.items()
        }
        props = sorted({p for k in game_def.entity_kinds.values() for p in k.get("params") or {}}
                       | set(spec.get("props") or ()))
        random.Random(f"props:{seed}").shuffle(props)
        self._props = {name: f"q{i}" if self.opaque else name
                       for i, name in enumerate(props, start=1)}
        self._symbols = (build_random_board_symbols(game_def, f"kinds:{seed}")
                         if self.opaque else {})

        self._level = level_def
        self.game_def = self._opaque_game(shapes)
        self.level_def = self._opaque_level(level_def)
        self._phrases = [(re.compile(p, re.MULTILINE), self._fill(r))
                         for p, r in spec.get("phrases", [])]
        self._forbidden = self._forbidden_patterns(level_def)

    @classmethod
    def load(cls, pack_dir: Path, game_def, level_def: dict, seed: int | str,
             names: str = "opaque") -> "OpaqueLabels":
        path = Path(pack_dir) / SPEC_FILE
        if not path.is_file():
            raise OpaqueLabelError(f"this pack has no {SPEC_FILE}")
        return cls(game_def, level_def, json.loads(path.read_text(encoding="utf-8")), seed, names)

    # ── Actions ──────────────────────────────────────────────────────────────

    def alias_action(self, action: dict) -> dict:
        alias, params = self._to_alias[action["action"]]
        out: dict[str, Any] = {"action": alias}
        for name, value in action.items():
            if name != "action":
                p_alias, values = params[name]
                out[p_alias] = values.get(value, value) if values else value
        return out

    def alias_actions(self, actions: list[dict]) -> list[dict]:
        """Aliased and re-sorted, so the order says nothing about the originals."""
        if not self.opaque:
            return actions
        return sorted((self.alias_action(a) for a in actions),
                      key=lambda a: json.dumps(a, sort_keys=True))

    def resolve(self, submitted: dict) -> dict | None:
        return resolve_anon_action(self._actions, submitted)

    # ── Prompt ───────────────────────────────────────────────────────────────

    def finish_prompt(self, prompt: str) -> str:
        """Relabel what the renderers print by id, then refuse any leak."""
        for pattern, replacement in self._phrases:
            prompt = pattern.sub(replacement, prompt)
        if not self.opaque:
            return prompt
        for name, label in self._props.items():
            prompt = re.sub(rf"\b{re.escape(name)}\b", label, prompt)
        for i, layer in enumerate(self._real.layers, start=1):
            prompt = prompt.replace(f"[{layer['id']}]", f"[layer {i}]")
        prompt = re.sub(r"(avatar: facing=)(\w+)",
                        lambda m: m[1] + self._value_label(m[2]), prompt)
        self.check(prompt)
        return prompt

    def check(self, text: str) -> None:
        for rows in _ENTITY_STATE.findall(text):
            for name in re.findall(r"(\w+)=", rows):
                if name != "facing" and name not in self._props.values():
                    raise OpaqueLabelError(
                        f"entity parameter {name!r} is undeclared; list it under props")
        for harness_text in _HARNESS_TEXT:
            text = text.replace(harness_text, "")
        for pattern in self._forbidden:
            match = pattern.search(text)
            if match:
                around = text[max(0, match.start() - 60):match.end() + 60]
                raise OpaqueLabelError(f"prompt leaks {match[0]!r}: ...{around}...")

    # ── Construction ─────────────────────────────────────────────────────────

    def _value_label(self, value: str) -> str:
        labels = {values[value] for _a, params in self._to_alias.values()
                  for _p, values in params.values() if value in values}
        return labels.pop() if len(labels) == 1 else "?"

    def _kind_name(self, kind_id: str) -> str:
        if kind_id not in self._real.entity_kinds:
            raise OpaqueLabelError(f"unknown kind {kind_id!r} in {SPEC_FILE}")
        if not self.opaque:
            return self._real.entity_kinds[kind_id].get("uiName") or kind_id
        return f"type {self._symbols[kind_id]}" if kind_id in self._symbols else "blank"

    def _fill(self, text: str) -> str:
        def label(match: re.Match) -> str:
            what, key = match[1], match[2]
            try:
                if what == "kind":
                    return self._kind_name(key)
                if what == "prop":
                    return self._props[key]
                parts = key.split(".", 2)
                alias, params = self._to_alias[parts[0]]
                if what == "action":
                    return alias
                p_alias, values = params[parts[1]]
                return p_alias if what == "param" else values[parts[2]]
            except (KeyError, IndexError):
                raise OpaqueLabelError(f"bad placeholder {match[0]} in {SPEC_FILE}") from None
        return _PLACEHOLDER.sub(label, text)

    def _rewrite(self, section: str, key: str) -> str:
        text = (self._spec.get(section) or {}).get(key)
        if text is None:
            raise OpaqueLabelError(f"{SPEC_FILE} has no {section} rewrite for {key!r}")
        return self._fill(text)

    def _opaque_game(self, shapes: list[dict]):
        real = self._real
        game = object.__new__(type(real))
        game.__dict__ = {k: v for k, v in real.__dict__.items()
                         if k != "_observation_kind_table"}
        if self.opaque:
            game.title = ""
        if real.description and not self._spec.get("description"):
            raise OpaqueLabelError(f"{SPEC_FILE} has no description")
        game.description = self._fill(self._spec.get("description") or "")
        # Only this level's goals: a pack may describe one goal per level.
        played = {g.get("id") for g in self._level.get("goals") or []}
        game.goal_descriptions = {g: self._rewrite("goals", g)
                                  for g in (real.goal_descriptions or {}) if g in played}
        if self.opaque:
            game.actions = [{**s, "entityKind": None, "color": None} for s in shapes]
        game.ui_readouts = [{**r, "label": self._rewrite("readouts", r["variable"])}
                            for r in (real.ui_readouts or [])]
        game.entity_kinds = {}
        for kind_id, kind in real.entity_kinds.items():
            new = {**kind, "uiName": self._kind_name(kind_id)} if self.opaque else dict(kind)
            symbol = self._symbols.get(kind_id)
            if symbol is not None:
                new["symbol"] = symbol
                if kind.get("observationSymbol") is not None:
                    new["observationSymbol"] = symbol
            if kind.get("description"):
                new["description"] = self._rewrite("kinds", kind_id)
            game.entity_kinds[kind_id] = new
        return game

    def _opaque_level(self, level_def: dict) -> dict:
        level = dict(level_def)
        if level_def.get("guide") and self._real.ui_show_guide:
            level["guide"] = self._rewrite("guides", level_def["id"])
        level["loseConditions"] = [
            {**c, "description": self._rewrite("lose", c["description"])}
            if c.get("description") else c
            for c in level_def.get("loseConditions") or []
        ]
        return level

    def _forbidden_patterns(self, level_def: dict) -> list[re.Pattern]:
        real = self._real
        words: set[str] = {real.title} if real.title else set()
        for kind_id, kind in real.entity_kinds.items():
            words |= {kind_id, kind.get("uiName") or kind_id}
        for action in real.actions:
            words.add(action["id"])
            for name, param in (action.get("params") or {}).items():
                words.add(name)
                words |= {v for v in param.get("values") or [] if isinstance(v, str)}
        words |= {layer["id"] for layer in real.layers} | set(self._props)
        words |= set((level_def.get("state") or {}).get("variables") or {})
        # Compound ids are also checked with spaces, as the renderers print them.
        words |= {w.replace("_", " ") for w in words}
        patterns = [re.escape(w) for w in sorted(words) if len(w) > 1]
        patterns += self._spec.get("forbidden", [])
        return [re.compile(rf"\b(?:{p})\b", re.IGNORECASE) for p in patterns]
