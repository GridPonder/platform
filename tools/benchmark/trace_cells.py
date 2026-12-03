"""Grid cells one benchmark step touched, for move heatmaps.

Shared by runner.py (``--trace`` entries) and heatmap.py (gold-path replay)
so both count cells the same way. Only read under --trace; untraced runs
never call into this module.
"""
from __future__ import annotations

from typing import Any

_NOT_PARAMS = frozenset({"action", "memory", "explanation"})


def selected_cell(game_def: Any, state: Any, level_def: dict) -> list[int] | None:
    """Cell an ``individual_actors`` selection points at, if any."""
    effective = game_def
    if hasattr(game_def, "with_system_overrides"):
        effective = game_def.with_system_overrides(level_def.get("systemOverrides"))
    for system in getattr(effective, "systems", []) or []:
        if system.get("type") == "individual_actors" and system.get("enabled", True):
            config = system.get("config") or {}
            raw = (getattr(state, "variables", {}) or {}).get(
                config.get("selectedPositionVariable", "selectedActorPosition"))
            if isinstance(raw, (list, tuple)) and len(raw) >= 2:
                x, y = int(raw[0]), int(raw[1])
                if 0 <= x < state.board.width and 0 <= y < state.board.height:
                    return [x, y]
            return None
    return None


def focus_cell(game_def: Any, state: Any, level_def: dict) -> tuple[str, list[int]] | None:
    """Where the agent "is": the avatar, else the selected piece."""
    avatar = state.avatar
    if avatar.enabled and avatar.position is not None:
        return "avatar", [avatar.position.x, avatar.position.y]
    selected = selected_cell(game_def, state, level_def)
    return ("selected", selected) if selected is not None else None


def target_cells(action: dict, width: int, height: int) -> list[list[int]]:
    """Every in-bounds [x, y] parameter of an action (clicks, placements)."""
    return [
        [v[0], v[1]] for k, v in action.items()
        if k not in _NOT_PARAMS
        and isinstance(v, (list, tuple)) and len(v) == 2
        and all(isinstance(c, int) and not isinstance(c, bool) for c in v)
        and 0 <= v[0] < width and 0 <= v[1] < height
    ]


def board_snapshot(state: Any) -> list[tuple]:
    """One comparable signature per cell (row-major) over every layer."""
    from engines.python._models import Pos

    board = state.board
    layer_ids = sorted(board.layers)
    snap = []
    for y in range(board.height):
        for x in range(board.width):
            pos = Pos(x, y)
            cell = []
            for layer_id in layer_ids:
                ent = board.get_entity(layer_id, pos)
                cell.append(None if ent is None
                            else (ent.kind, repr(sorted((getattr(ent, "params", None) or {}).items()))))
            snap.append(tuple(cell))
    return snap


def changed_cells(before: list[tuple] | None, after: list[tuple], width: int) -> list[list[int]]:
    """Cells whose contents differ between two snapshots of one board."""
    if before is None or len(before) != len(after):
        return []
    return [[i % width, i // width] for i, (a, b) in enumerate(zip(before, after)) if a != b]


def step_cells(game_def: Any, state: Any, level_def: dict, action: dict,
               before: list[tuple] | None = None) -> dict:
    """Cells of one step, read from the state after it.

    avatar: the avatar's cell; selected: the selected piece's cell in games
    without an avatar; targets: positions the action named; changed: cells
    whose board contents the step changed (needs the snapshot from before)."""
    cells: dict = {}
    focus = focus_cell(game_def, state, level_def)
    if focus is not None:
        cells[focus[0]] = focus[1]
    targets = target_cells(action, state.board.width, state.board.height)
    if targets:
        cells["targets"] = targets
    if before is not None:
        changed = changed_cells(before, board_snapshot(state), state.board.width)
        if changed:
            cells["changed"] = changed
    return cells
