from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

import curriculum
from curriculum import (
    NOTEBOOK_MAX_CHARS,
    TRACE_MAX_CHARS,
    build_reflection_prompt,
    cut_at_sentence,
    reflect_notebook,
    render_trace,
    ReflectionResult,
    advance_session_state,
    atomic_write_json,
    empty_session_state,
    load_pending_checkpoint,
    load_session_state,
    normalize_notebook,
    pending_checkpoint,
)
from instructions import InstructionPayload


def _reflection(notebook: str) -> ReflectionResult:
    return ReflectionResult(
        notebook=notebook,
        latency_ms=10,
        input_tokens=2,
        reasoning_tokens=0,
        output_tokens=3,
        cost_usd=0.01,
        cost_source="test",
        response_digest="sha256:test",
    )


def _instruction() -> InstructionPayload:
    return InstructionPayload(
        policy="authored-v1",
        pack_id="game",
        level_id="level-1",
        level_index=0,
        sequence_index=1,
        stage_index=0,
        game_title="Game",
        game_description="Rules",
        stories=(),
        level_title="Level",
        guide="Guide",
        rendered_goal="Goal",
        omitted_media=(),
        source_files=("game/game.json",),
        digest="sha256:instruction",
    )


def test_session_state_requires_contiguous_prefix() -> None:
    expected = empty_session_state(
        session_key="sha256:session",
        study_id="study",
        model_id="model",
        model_role="frontier",
        pack_id="game",
        configuration_id="curriculum-single-text",
        instruction_policy="authored-v1",
        expected_episode_ids=["one", "two"],
    )
    advanced = advance_session_state(
        expected,
        episode_id="one",
        notebook="rule",
        reflection=_reflection("rule"),
        outcome={"success": True, "actions_total": 2, "llm_calls": 2},
    )
    with TemporaryDirectory() as temp:
        path = Path(temp) / "session.json"
        atomic_write_json(path, advanced)
        assert load_session_state(path, expected)["cursor"] == 1
        broken = dict(advanced)
        broken["completed_episode_ids"] = ["two"]
        atomic_write_json(path, broken)
        try:
            load_session_state(path, expected)
        except ValueError as exc:
            assert "Non-contiguous" in str(exc)
        else:
            raise AssertionError("non-contiguous session should fail")


def test_pending_gameplay_checkpoint_detects_changes() -> None:
    instruction = _instruction()
    pending = pending_checkpoint(
        episode={"episode_id": "episode"},
        instruction=instruction,
        notebook_before="before",
        gameplay_result={"success": False, "actions_total": 3},
    )
    with TemporaryDirectory() as temp:
        path = Path(temp) / "pending.json"
        atomic_write_json(path, pending)
        loaded = load_pending_checkpoint(
            path,
            episode_id="episode",
            instruction_digest=instruction.digest,
            notebook_before="before",
        )
        assert loaded is not None
        pending["gameplay_result"]["actions_total"] = 4
        atomic_write_json(path, pending)
        try:
            load_pending_checkpoint(
                path,
                episode_id="episode",
                instruction_digest=instruction.digest,
                notebook_before="before",
            )
        except ValueError as exc:
            assert "gameplay digest" in str(exc)
        else:
            raise AssertionError("modified pending gameplay should fail")


def test_normalize_keeps_the_whole_note() -> None:
    long = "x" * (NOTEBOOK_MAX_CHARS + 100)
    assert normalize_notebook('{"notebook":"' + long + '"}') == long


def test_cut_at_sentence_ends_on_a_full_sentence() -> None:
    text = ("Rule one holds. " * 200).strip()
    cut = cut_at_sentence(text)
    assert len(cut) <= NOTEBOOK_MAX_CHARS
    assert cut.endswith("Rule one holds.")
    assert cut_at_sentence("short.") == "short."
    assert len(cut_at_sentence("x" * 3000)) == NOTEBOOK_MAX_CHARS


def test_session_refuses_another_reflection_protocol() -> None:
    expected = empty_session_state(
        session_key="sha256:session", study_id="study", model_id="model",
        model_role="frontier", pack_id="game",
        configuration_id="curriculum-single-text",
        instruction_policy="authored-v1", expected_episode_ids=["one"],
    )
    old = {k: v for k, v in expected.items() if k != "reflection_protocol"}
    with TemporaryDirectory() as temp:
        path = Path(temp) / "session.json"
        atomic_write_json(path, old)
        with pytest.raises(ValueError, match="reflection_protocol"):
            load_session_state(path, expected)


_TRACE = [
    {"attempt": 1, "step": 1, "action": {"action": "move", "direction": "up"},
     "result": "accepted"},
    {"attempt": 1, "step": 2, "action": {"action": "move", "direction": "up"},
     "result": "accepted"},
    {"attempt": 1, "step": 3, "action": {"action": "push", "direction": "left"},
     "result": "rejected", "detail": "the crate is stuck"},
    {"attempt": 1, "step": 4, "action": {"action": "move", "direction": "up"},
     "result": "lost", "detail": "fell in the river"},
    {"attempt": 1, "result": "reset", "reason": "lost"},
    {"attempt": 2, "step": 5,
     "action": {"action": "tap", "position": [1, 2]}, "result": "accepted"},
    {"attempt": 2, "step": 6, "action": {"action": "move", "direction": "down"},
     "result": "won"},
    {"attempt": 2, "result": "end", "outcome": "won"},
]


def test_render_trace_is_compact_and_complete() -> None:
    assert render_trace(_TRACE) == (
        "Attempt 1 (lost):\n"
        "- move up x2\n"
        "- push left -> REJECTED (the crate is stuck)\n"
        "- move up -> LOST (fell in the river)\n"
        "Attempt 2 (won):\n"
        "- tap [1, 2]\n"
        "- move down -> WON"
    )
    assert render_trace(None) == "(no play record available)"
    assert render_trace([]) == "(no actions were taken)"


def test_render_trace_keeps_newest_attempts_within_the_limit() -> None:
    attempt_two = render_trace(_TRACE[5:])
    limited = render_trace(_TRACE, max_chars=len(attempt_two) + 5)
    assert limited == "(1 earlier attempt(s) omitted)\n" + attempt_two

    many = [
        {"attempt": 1, "step": i, "result": "accepted",
         "action": {"action": "move", "direction": ["up", "down"][i % 2]}}
        for i in range(2000)
    ]
    text = render_trace(many)
    assert len(text) <= TRACE_MAX_CHARS + 50
    assert "earlier steps of this attempt omitted" in text
    assert text.rstrip().endswith("- move down")


def test_reflection_prompt_states_limit_and_shows_play() -> None:
    prompt = build_reflection_prompt(
        instruction=_instruction(),
        notebook_before="",
        gameplay_result={"success": True, "trace": _TRACE},
    )
    assert "at most\n2,000 characters" in prompt
    assert "- push left -> REJECTED (the crate is stuck)" in prompt


def _fake_llm(replies: list[str]):
    calls: list[str] = []

    def call(prompt, *_args, **_kwargs):
        calls.append(prompt)
        return replies[len(calls) - 1], 5.0, 10, 0, 20, 0.01, None

    return call, calls


def _reflect(monkeypatch, replies: list[str]):
    call, calls = _fake_llm(replies)
    monkeypatch.setattr(curriculum, "call_llm", call)
    result = reflect_notebook(
        instruction=_instruction(), notebook_before="",
        gameplay_result={"success": False, "trace": []},
        model={"model": "fake"}, variant={}, timeout_s=None,
    )
    return result, calls


def _note(text: str) -> str:
    return '{"notebook": "' + text + '"}'


def test_short_note_needs_one_call(monkeypatch) -> None:
    result, calls = _reflect(monkeypatch, [_note("Crates sink.")])
    assert len(calls) == 1
    assert (result.notebook, result.calls, result.truncated) == ("Crates sink.", 1, False)


def test_long_note_is_sent_back_once(monkeypatch) -> None:
    long = "Crates sink. " * 200
    result, calls = _reflect(monkeypatch, [_note(long), _note("Crates sink.")])
    assert len(calls) == 2
    assert "is 2,599 characters long" in calls[1]
    assert result.notebook == "Crates sink."
    assert (result.calls, result.truncated, result.chars_written) == (2, False, 12)
    assert result.input_tokens == 20 and result.cost_usd == pytest.approx(0.02)


def test_still_long_or_broken_rewrite_is_cut_at_a_sentence(monkeypatch) -> None:
    long = ("Crates sink. " * 200).strip()
    for rewrite in (_note(long), "not json"):
        result, _ = _reflect(monkeypatch, [_note(long), rewrite])
        assert result.truncated and result.calls == 2
        assert result.chars_written == len(long)
        assert len(result.notebook) <= NOTEBOOK_MAX_CHARS
        assert result.notebook.endswith("Crates sink.")
