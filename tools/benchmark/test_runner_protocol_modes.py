"""Optional runner protocol modes: --explain, --min-moves-before-give-up and
--give-up-uses-attempt. Defaults must keep the historical protocol."""
from __future__ import annotations

from test_runner_feedback import _LEFT, _SELECT, _run

_GIVE_UP = {"action": "give_up"}


def _explained(action: dict, text: str = "because") -> dict:
    return {**action, "explanation": text}


def test_explain_refuses_an_unexplained_action_at_no_cost():
    events = _run([_SELECT, _explained(_SELECT)], "--explain")
    rejected = [e for e in events if e["event"] == "rejected"]
    assert len(rejected) == 1
    assert rejected[0]["reason"] == "schema"
    assert "explanation" in rejected[0]["detail"]
    states = [e for e in events if e["event"] == "state"]
    assert states[1]["actions_total"] == 0      # the refusal cost nothing
    assert states[2]["actions_total"] == 1      # the explained action ran


def test_explain_rejects_blank_explanations_and_never_passes_them_to_the_engine():
    events = _run([_explained(_SELECT, "   "), _explained(_SELECT)], "--explain")
    assert [e["event"] for e in events].count("rejected") == 1
    # an explained action must not fail parameter validation
    assert events[-1]["event"] == "state" and events[-1]["actions_total"] == 1


def test_explain_prompt_states_the_rule_and_shows_it_in_examples():
    prompt = _run([], "--explain")[0]["prompt"]
    assert "EXPLANATIONS REQUIRED" in prompt
    assert '"explanation": ' in prompt
    assert "EXPLANATIONS REQUIRED" not in _run([])[0]["prompt"]


def test_min_moves_refuses_an_early_give_up_and_drops_the_advice():
    events = _run([_GIVE_UP, _SELECT, _LEFT, _GIVE_UP],
                  "--min-moves-before-give-up", "1", "--max-attempts", "3")
    first = events[0]["prompt"]
    assert "give up early" not in first
    assert "refused until you have made at least 1 moves" in first
    kinds = [e["event"] for e in events]
    assert kinds.count("rejected") == 1
    assert "reset" in kinds                     # the later give_up went through
    assert "give up early" in _run([])[0]["prompt"]


def test_give_up_uses_attempt_ends_the_run_on_the_last_attempt():
    events = _run([_GIVE_UP, _GIVE_UP], "--give-up-uses-attempt", "--max-attempts", "2")
    assert events[-1]["event"] == "lost"
    assert events[-1]["loss_reason"] == "given up"
    assert events[-1]["attempts"] == 2


def test_give_up_resets_for_free_by_default():
    events = _run([_GIVE_UP, _GIVE_UP, _GIVE_UP], "--max-attempts", "2")
    assert all(e["event"] != "lost" for e in events)
    assert [e["event"] for e in events].count("reset") == 3


def test_fresh_attempts_forget_memory_and_history():
    events = _run([{**_GIVE_UP, "memory": "secret plan"}, _SELECT],
                  "--fresh-attempts", "--max-attempts", "3")
    states = [e for e in events if e["event"] == "state"]
    second = states[1]["prompt"]
    assert "secret plan" not in second
    assert "PREVIOUS ATTEMPT" not in second
    assert "Attempt 1 | Total actions across all attempts: 0" in second
    assert states[1]["attempt"] == 2            # the record still counts it


def test_without_fresh_attempts_memory_survives_a_reset():
    events = _run([{**_GIVE_UP, "memory": "secret plan"}, _SELECT], "--max-attempts", "3")
    second = [e for e in events if e["event"] == "state"][1]["prompt"]
    assert "secret plan" in second and "PREVIOUS ATTEMPT" in second


def test_min_moves_keeps_the_attempt_allowance_notice():
    prompt = _run([], "--min-moves-before-give-up", "5", "--give-up-uses-attempt",
                  "--max-attempts", "3")[0]["prompt"]
    assert "You have up to 3 attempts on this level." in prompt
    assert "give up early" not in prompt


def test_min_moves_works_with_a_single_attempt():
    """--min-moves-before-give-up already drops the "give up early" advice that
    the one-attempt rewrite otherwise expects to find."""
    for args in (("--single-attempt",),
                 ("--give-up-uses-attempt", "--max-attempts", "1")):
        prompt = _run([], "--min-moves-before-give-up", "5", *args)[0]["prompt"]
        assert "exactly ONE attempt" in prompt
        assert "give up early" not in prompt
        assert "refused until you have made at least 5 moves" in prompt
