"""Durable curriculum notebook checkpoints and reflection calls."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from agent_client import call_llm, extract_action, extract_actions_list
from connector_api import estimate_cost
from instructions import InstructionPayload, sha256_json, sha256_text


NOTEBOOK_MAX_CHARS = 2_000
REFLECTION_MAX_TOKENS = 4_096
TRACE_MAX_CHARS = 6_000
# Bump when the reflection prompt or its handling changes. Sessions record it
# and refuse to resume under a different protocol.
REFLECTION_PROTOCOL = "reflection-v2"


def atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(value, indent=2) + "\n")
    temp.replace(path)


def notebook_digest(notebook: str) -> str:
    return sha256_text(notebook.strip())


def session_file_name(session_key: str) -> str:
    return session_key.removeprefix("sha256:") + ".json"


@dataclass(frozen=True)
class ReflectionResult:
    notebook: str
    latency_ms: float
    input_tokens: int
    reasoning_tokens: int
    output_tokens: int
    cost_usd: float | None
    cost_source: str
    response_digest: str
    # Model calls used: 1, or 2 when an over-long note was sent back once.
    calls: int = 1
    # Length of the model's final note before any cut.
    chars_written: int | None = None
    # True when the note was still too long and was cut at a sentence end.
    truncated: bool = False

    def public_metadata(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "chars_written": self.chars_written,
            "truncated": self.truncated,
            "latency_ms": self.latency_ms,
            "input_tokens": self.input_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": self.cost_usd,
            "cost_source": self.cost_source,
            "response_digest": self.response_digest,
        }


def empty_session_state(
    *,
    session_key: str,
    study_id: str,
    model_id: str,
    model_role: str,
    pack_id: str,
    configuration_id: str,
    instruction_policy: str,
    expected_episode_ids: list[str],
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "session_key": session_key,
        "study_id": study_id,
        "model_id": model_id,
        "model_role": model_role,
        "pack_id": pack_id,
        "configuration_id": configuration_id,
        "instruction_policy": instruction_policy,
        "reflection_protocol": REFLECTION_PROTOCOL,
        "expected_episode_ids": expected_episode_ids,
        "cursor": 0,
        "completed_episode_ids": [],
        "notebook": "",
        "notebook_digest": notebook_digest(""),
        "notebook_history": [],
    }


def load_session_state(
    path: Path,
    expected: dict[str, Any],
) -> dict[str, Any]:
    if not path.is_file():
        return expected
    state = json.loads(path.read_text())
    immutable_fields = [
        "schema_version",
        "session_key",
        "study_id",
        "model_id",
        "model_role",
        "pack_id",
        "configuration_id",
        "instruction_policy",
        "reflection_protocol",
        "expected_episode_ids",
    ]
    mismatches = [
        field for field in immutable_fields
        if state.get(field) != expected.get(field)
    ]
    if mismatches:
        raise ValueError(
            f"Incompatible curriculum session checkpoint {path}: "
            + ", ".join(mismatches)
        )
    completed = list(state.get("completed_episode_ids") or [])
    expected_ids = list(expected["expected_episode_ids"])
    if completed != expected_ids[: len(completed)]:
        raise ValueError(
            f"Non-contiguous curriculum checkpoint in {path}"
        )
    if int(state.get("cursor", -1)) != len(completed):
        raise ValueError(f"Curriculum cursor mismatch in {path}")
    notebook = str(state.get("notebook") or "")
    if state.get("notebook_digest") != notebook_digest(notebook):
        raise ValueError(f"Curriculum notebook digest mismatch in {path}")
    return state


def advance_session_state(
    state: dict[str, Any],
    *,
    episode_id: str,
    notebook: str,
    reflection: ReflectionResult,
    outcome: dict[str, Any],
) -> dict[str, Any]:
    expected_ids = list(state["expected_episode_ids"])
    cursor = int(state["cursor"])
    if cursor >= len(expected_ids) or expected_ids[cursor] != episode_id:
        raise ValueError(
            f"Cannot advance session at cursor {cursor} with {episode_id}"
        )
    before = str(state.get("notebook") or "")
    updated = dict(state)
    updated["cursor"] = cursor + 1
    updated["completed_episode_ids"] = [
        *list(state.get("completed_episode_ids") or []),
        episode_id,
    ]
    updated["notebook"] = notebook
    updated["notebook_digest"] = notebook_digest(notebook)
    updated["notebook_history"] = [
        *list(state.get("notebook_history") or []),
        {
            "episode_id": episode_id,
            "notebook_before_digest": notebook_digest(before),
            "notebook_before_chars": len(before),
            "notebook_after_digest": notebook_digest(notebook),
            "notebook_after_chars": len(notebook),
            "reflection": reflection.public_metadata(),
            "success": bool(outcome.get("success")),
            "actions_total": outcome.get("actions_total"),
            "llm_calls": outcome.get("llm_calls"),
        },
    ]
    return updated


def tactical_memory_updates(result: dict[str, Any]) -> list[str]:
    updates: list[str] = []
    mode = str(result.get("inference_mode") or "single")
    max_n = result.get("max_n")
    for entry in result.get("llm_log") or []:
        response = str(entry.get("response") or "")
        memory: str | None = None
        if mode == "single":
            action = extract_action(response)
            if action and isinstance(action.get("memory"), str):
                memory = action["memory"]
        else:
            _, memory = extract_actions_list(response, max_n=max_n)
        if memory:
            normalized = " ".join(memory.split())
            if normalized and (not updates or updates[-1] != normalized):
                updates.append(normalized)
    return updates[-8:]


def _action_text(action: dict[str, Any]) -> str:
    """`{"action": "move", "direction": "up"}` -> `move up`."""
    name = str(action.get("action"))
    params = {k: v for k, v in action.items() if k != "action"}
    if not params:
        return name
    if len(params) == 1:
        value = next(iter(params.values()))
        return f"{name} {json.dumps(value) if not isinstance(value, str) else value}"
    return name + " " + " ".join(
        f"{k}={json.dumps(v) if not isinstance(v, str) else v}"
        for k, v in params.items()
    )


def _render_attempt(attempt: int, steps: list[dict[str, Any]]) -> list[str]:
    """One header line plus one line per run of identical accepted actions."""
    ending = "still open"
    for entry in steps:
        if entry.get("result") == "reset":
            ending = {
                "lost": "lost",
                "limit": "ended at the move limit",
                "voluntary": "given up",
            }.get(str(entry.get("reason")), str(entry.get("reason")))
        elif entry.get("result") == "end":
            ending = str(entry.get("outcome"))
            if entry.get("reason"):
                ending += f" ({entry['reason']})"
    lines = [f"Attempt {attempt} ({ending}):"]
    for entry in steps:
        result = entry.get("result")
        if result in ("reset", "end"):
            continue
        text = _action_text(entry.get("action") or {})
        if result == "accepted":
            last = lines[-1]
            match = re.fullmatch(r"- (.*?)(?: x(\d+))?", last)
            if len(lines) > 1 and match and match.group(1) == text:
                count = int(match.group(2) or 1) + 1
                lines[-1] = f"- {text} x{count}"
                continue
            lines.append(f"- {text}")
        elif result == "rejected":
            lines.append(f"- {text} -> REJECTED ({entry.get('detail')})")
        elif result == "lost":
            lines.append(f"- {text} -> LOST ({entry.get('detail')})")
        elif result == "won":
            lines.append(f"- {text} -> WON")
        elif result == "give_up":
            lines.append("- give_up")
    return lines


def render_trace(
    trace: list[dict[str, Any]] | None,
    max_chars: int = TRACE_MAX_CHARS,
) -> str:
    """Compact play record for reflection, at most `max_chars`.

    Whole attempts are kept newest first. If even the newest attempt does not
    fit, its latest lines are kept. Any omission is stated.
    """
    if trace is None:
        return "(no play record available)"
    if not trace:
        return "(no actions were taken)"
    attempts: dict[int, list[dict[str, Any]]] = {}
    for entry in trace:
        attempts.setdefault(int(entry.get("attempt") or 1), []).append(entry)
    blocks = [
        "\n".join(_render_attempt(number, steps))
        for number, steps in sorted(attempts.items())
    ]
    kept: list[str] = []
    used = 0
    for block in reversed(blocks):
        cost = len(block) + (1 if kept else 0)
        if used + cost > max_chars:
            break
        kept.insert(0, block)
        used += cost
    omitted = len(blocks) - len(kept)
    if not kept:
        lines = blocks[-1].split("\n")
        header, body = lines[0], lines[1:]
        note = "  (earlier steps of this attempt omitted)"
        budget = max_chars - len(header) - len(note) - 2
        tail: list[str] = []
        for line in reversed(body):
            if len(line) + 1 > budget:
                break
            tail.insert(0, line)
            budget -= len(line) + 1
        kept = ["\n".join([header, note, *tail])]
        omitted = len(blocks) - 1
    text = "\n".join(kept)
    if omitted:
        text = f"({omitted} earlier attempt(s) omitted)\n" + text
    return text


def build_reflection_prompt(
    *,
    instruction: InstructionPayload,
    notebook_before: str,
    gameplay_result: dict[str, Any],
) -> str:
    memories = tactical_memory_updates(gameplay_result)
    memory_text = "\n".join(f"- {item}" for item in memories) or "- none"
    outcome = "solved" if gameplay_result.get("success") else "not solved"
    play_record = render_trace(gameplay_result.get("trace"))
    return f"""You maintain a compact notebook of reusable rules for one grid game.

Update the notebook using only evidence from the completed level. Keep mechanics,
invariants, reusable strategies, and explicitly uncertain hypotheses. Remove exact
coordinates, completed layouts, level-specific move sequences, and stale claims.
Do not claim an uncertain rule as fact. The notebook must be at most
{NOTEBOOK_MAX_CHARS:,} characters. Return JSON only:
{{"notebook": "..."}}

GAME: {instruction.game_title}
GAME DESCRIPTION: {instruction.game_description}
LEVEL: {instruction.level_title}
VISIBLE GUIDE: {instruction.guide or "(none)"}
GOAL: {instruction.rendered_goal}
OUTCOME: {outcome}
ACTIONS: {gameplay_result.get("actions_total")}
CALLS: {gameplay_result.get("llm_calls")}
REJECTIONS: {gameplay_result.get("rejections")}
RESETS: {gameplay_result.get("resets")}

PREVIOUS NOTEBOOK:
{notebook_before or "(empty)"}

TACTICAL MEMORY WRITTEN DURING PLAY:
{memory_text}

WHAT HAPPENED IN THIS LEVEL (your actions in order; "xN" = repeated N times):
{play_record}
"""


def build_rewrite_prompt(notebook: str) -> str:
    return f"""Your notebook is {len(notebook):,} characters long. The limit is
{NOTEBOOK_MAX_CHARS:,} characters. Rewrite it to fit, keeping the most useful
rules and strategies. Return JSON only:
{{"notebook": "..."}}

NOTEBOOK:
{notebook}
"""


def cut_at_sentence(text: str, max_chars: int = NOTEBOOK_MAX_CHARS) -> str:
    """Cut to at most `max_chars`, ending at the last sentence or line end."""
    if len(text) <= max_chars:
        return text
    head = text[:max_chars]
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s|$)|\n", head)]
    if ends:
        return head[: ends[-1]].rstrip()
    return head.rstrip()


def _first_json_object(text: str) -> dict[str, Any] | None:
    start_positions = [match.start() for match in re.finditer(r"\{", text)]
    for start in start_positions:
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if escaped:
                escaped = False
                continue
            if char == "\\":
                escaped = True
                continue
            if char == '"':
                in_string = not in_string
                continue
            if in_string:
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    try:
                        value = json.loads(text[start : index + 1])
                    except json.JSONDecodeError:
                        break
                    return value if isinstance(value, dict) else None
    return None


def normalize_notebook(response_text: str) -> str:
    parsed = _first_json_object(response_text)
    if parsed is None or not isinstance(parsed.get("notebook"), str):
        raise ValueError("Reflection response did not contain a notebook string")
    return parsed["notebook"].strip()


def _call_reflection(
    prompt: str,
    *,
    model: dict[str, Any],
    variant: dict[str, Any],
    timeout_s: float | None,
) -> tuple[str, float, int, int, int, float | None, str]:
    connector_model = model.get("model") or model.get("litellm_model")
    if not connector_model:
        raise ValueError("Reflection model has no connector identifier")
    started = time.monotonic()
    (
        response_text,
        latency_ms,
        input_tokens,
        reasoning_tokens,
        output_tokens,
        cost_usd,
        _reasoning,
    ) = call_llm(
        prompt,
        str(connector_model),
        dict(variant.get("params") or {}),
        max_tokens=REFLECTION_MAX_TOKENS,
        request_timeout=timeout_s,
        connector=str(model.get("connector", "litellm")),
    )
    latency_ms = latency_ms or (time.monotonic() - started) * 1000
    cost_source = "connector"
    if cost_usd is None:
        cost_usd = estimate_cost(input_tokens, output_tokens, model.get("pricing"))
        cost_source = (
            "configured_estimate" if cost_usd is not None else "unavailable"
        )
    return (
        response_text, latency_ms, input_tokens, reasoning_tokens,
        output_tokens, cost_usd, cost_source,
    )


def reflect_notebook(
    *,
    instruction: InstructionPayload,
    notebook_before: str,
    gameplay_result: dict[str, Any],
    model: dict[str, Any],
    variant: dict[str, Any],
    timeout_s: float | None,
) -> ReflectionResult:
    """Ask for an updated notebook; send an over-long one back once.

    If the rewrite is still too long or unreadable, the longer note is cut at
    its last sentence end and flagged `truncated`.
    """
    prompt = build_reflection_prompt(
        instruction=instruction,
        notebook_before=notebook_before,
        gameplay_result=gameplay_result,
    )
    first = _call_reflection(prompt, model=model, variant=variant, timeout_s=timeout_s)
    notebook = normalize_notebook(first[0])
    calls = [first]
    if len(notebook) > NOTEBOOK_MAX_CHARS:
        second = _call_reflection(
            build_rewrite_prompt(notebook),
            model=model, variant=variant, timeout_s=timeout_s,
        )
        calls.append(second)
        try:
            notebook = normalize_notebook(second[0])
        except ValueError:
            pass
    chars_written = len(notebook)
    truncated = chars_written > NOTEBOOK_MAX_CHARS
    if truncated:
        notebook = cut_at_sentence(notebook)
    costs = [call[5] for call in calls]
    sources = {call[6] for call in calls}
    return ReflectionResult(
        notebook=notebook,
        latency_ms=sum(call[1] for call in calls),
        input_tokens=sum(call[2] for call in calls),
        reasoning_tokens=sum(call[3] for call in calls),
        output_tokens=sum(call[4] for call in calls),
        cost_usd=None if any(c is None for c in costs) else sum(costs),
        cost_source=sources.pop() if len(sources) == 1 else "mixed",
        response_digest=sha256_text("\n".join(call[0] for call in calls)),
        calls=len(calls),
        chars_written=chars_written,
        truncated=truncated,
    )


def pending_checkpoint(
    *,
    episode: dict[str, Any],
    instruction: InstructionPayload,
    notebook_before: str,
    gameplay_result: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "episode": episode,
        "instruction_digest": instruction.digest,
        "notebook_before": notebook_before,
        "notebook_before_digest": notebook_digest(notebook_before),
        "gameplay_result": gameplay_result,
        "gameplay_result_digest": sha256_json(gameplay_result),
    }


def load_pending_checkpoint(
    path: Path,
    *,
    episode_id: str,
    instruction_digest: str,
    notebook_before: str,
) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    pending = json.loads(path.read_text())
    if pending.get("episode", {}).get("episode_id") != episode_id:
        raise ValueError(f"Pending checkpoint episode mismatch in {path}")
    if pending.get("instruction_digest") != instruction_digest:
        raise ValueError(f"Pending checkpoint instruction mismatch in {path}")
    if pending.get("notebook_before_digest") != notebook_digest(notebook_before):
        raise ValueError(f"Pending checkpoint notebook mismatch in {path}")
    gameplay_result = pending.get("gameplay_result")
    if pending.get("gameplay_result_digest") != sha256_json(gameplay_result):
        raise ValueError(f"Pending gameplay digest mismatch in {path}")
    return pending
