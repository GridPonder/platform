from engines.python._game_def import GameDef
from engines.python._turn_engine import TurnEngine
from engines.python.test_action_enum import _machine_game, _machine_level
from tools.solver.engine_adapter import EngineState, _turn_period


def test_slow_actor_phase_is_in_solver_key():
    game = _machine_game(2)
    level = _machine_level(1)
    engine = TurnEngine(game, level)
    period = _turn_period(game, level)
    first = EngineState(engine.state.copy(), period)
    first_engine_key = engine.state_key()
    engine.execute_turn("wait", {})
    second = EngineState(engine.state.copy(), period)
    assert first_engine_key != engine.state_key()
    engine.execute_turn("wait", {})
    third = EngineState(engine.state.copy(), period)
    assert first != second
    assert first == third
    assert first_engine_key == engine.state_key()


def test_period_uses_all_configured_frequencies_and_overrides():
    game = GameDef({"systems": [{"id": "actors", "type": "follower_npcs",
        "config": {"behaviors": {"a": {"frequency": 2}, "b": {"frequency": 3}}}}]})
    assert _turn_period(game, {}) == 6
    assert _turn_period(game, {"systemOverrides": {"actors": {"enabled": False}}}) == 1
