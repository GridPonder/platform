"""RigidPivotSystem — generic 2-node hinged arm with swept-quadrant collision."""
from __future__ import annotations

from .. import _events as ev
from .._game_def import GameDef
from .._models import Entity, GameState, Pos
from ._base import GameSystem, config_list

_CARGO_PARAMS = "__rigid_pivot_cargo_params"


def _sign(v: int) -> int:
    return 1 if v > 0 else (-1 if v < 0 else 0)


class RigidPivotSystem(GameSystem):
    """Controls a rigid two-node hinged arm (anchor + tip) on a 2D grid."""

    def __init__(self, sys_id: str):
        super().__init__(sys_id, "rigid_pivot")

    def _settle_key_gates(self, state: GameState, game: GameDef) -> bool:
        config = game.system_config(self.id)
        links = config_list(config, "keyGateLinks", [])
        if not links:
            return True
        objects = state.board.layers.get(config.get("obstacleLayer", "objects"))
        actors = state.board.layers.get(config.get("actorLayer", "actors"))
        if objects is None or actors is None:
            return False
        closed = config.get("keyGateClosedKind", "gate_closed")
        opened = config.get("keyGateOpenKind", "gate_open")
        if closed not in game.entity_kinds or opened not in game.entity_kinds:
            return False
        ends = [p for p, e in actors.entries() if e.kind in (
            config.get("anchorKind", "anchor"), config.get("tipKind", "tip"),
            config.get("loadedTipKind", "tip_loaded"))]
        occupied = set(ends)
        if len(ends) == 2:
            a, b = ends
            dx, dy = _sign(b.x-a.x), _sign(b.y-a.y)
            occupied.update(Pos(a.x+dx*i, a.y+dy*i)
                            for i in range(abs(b.x-a.x)+abs(b.y-a.y)+1))
        planned = []
        for link in links:
            socket = Pos.from_json(link["socket"])
            key = objects.get(socket)
            is_open = key is not None and key.kind == config.get("coreKind", "core")
            for raw in link["cells"]:
                pos = Pos.from_json(raw)
                gate = objects.get(pos)
                if gate is None or gate.kind not in (closed, opened):
                    return False
                if not is_open and pos in occupied:
                    return False
                planned.append((pos, gate, opened if is_open else closed))
        for pos, gate, kind in planned:
            if gate.kind != kind:
                objects.set(pos, Entity(kind, dict(gate.params)))
        return True

    def execute_load_settle(self, state: GameState, game: GameDef) -> list[dict]:
        self._settle_key_gates(state, game)
        return []

    def execute_derive_state(self, state: GameState, game: GameDef) -> None:
        config = game.system_config(self.id)
        variable = config.get('hazardVariable')
        tags = config.get('hazardTags')
        if not isinstance(variable, str) or not variable or not isinstance(tags, list) or not tags:
            return
        actors = state.board.layers.get(config.get('actorLayer', 'actors'))
        ground = state.board.layers.get(config.get('groundLayer', 'ground'))
        raw_actor_kinds = config.get('hazardActorKinds')
        if isinstance(raw_actor_kinds, list) and raw_actor_kinds:
            kinds = {k for k in raw_actor_kinds if isinstance(k, str) and k}
        else:
            kinds = {
                config.get('anchorKind', 'anchor'),
                config.get('tipKind', 'tip'),
                config.get('loadedTipKind', 'tip_loaded'),
            }
        state.variables[variable] = sum(
            e.kind in kinds and (tile := ground.get(p)) is not None
            and any(isinstance(tag, str) and game.has_tag(tile.kind, tag) for tag in tags)
            for p, e in actors.entries()
        ) if actors is not None and ground is not None else 0

    def execute_action_resolution(
        self, action: dict, state: GameState, game: GameDef
    ) -> list[dict]:
        config = game.system_config(self.id)
        action_id = action.get("actionId")
        pivot_cw = config.get("pivotCwAction", "pivot_cw")
        pivot_ccw = config.get("pivotCcwAction", "pivot_ccw")
        swap_act = config.get("swapAction", "swap_ends")
        len_act = config.get("toggleLengthAction", "toggle_length")
        carry_act = config.get("carryAction", "grab_drop")

        if action_id not in (pivot_cw, pivot_ccw, swap_act, len_act, carry_act):
            return []

        actor_layer_id = config.get("actorLayer", "actors")
        obstacle_layer_id = config.get("obstacleLayer", "objects")
        ground_layer_id = config.get("groundLayer", "ground")
        anchor_kind = config.get("anchorKind", "anchor")
        tip_kind = config.get("tipKind", "tip")
        loaded_tip_kind = config.get("loadedTipKind", "tip_loaded")
        core_kind = config.get("coreKind", "core")

        actor_layer = state.board.layers.get(actor_layer_id)
        if actor_layer is None:
            return [ev.action_vetoed()]

        anchor_pos: Pos | None = None
        anchor_ent: Entity | None = None
        tip_pos: Pos | None = None
        tip_ent: Entity | None = None
        for pos, ent in actor_layer.entries():
            if ent.kind == anchor_kind and anchor_pos is None:
                anchor_pos = pos
                anchor_ent = ent
            elif ent.kind in (tip_kind, loaded_tip_kind) and tip_pos is None:
                tip_pos = pos
                tip_ent = ent
        if anchor_pos is None or tip_pos is None or anchor_ent is None or tip_ent is None:
            return [ev.action_vetoed()]

        is_loaded = tip_ent.kind == loaded_tip_kind
        obstacle_layer = state.board.layers.get(obstacle_layer_id)
        ground_layer = state.board.layers.get(ground_layer_id)
        blocked_tags = config_list(config, "blockedByTags", ["solid"])
        pushable_tags = config_list(config, "pushableTags", ["pushable"])
        no_anchor_tags = config_list(config, "noAnchorTags", ["chasm"])
        length_pad_tags = config_list(config, "lengthPadTags", ["length_pad"])
        length_pad3_tags = config_list(config, "lengthPad3Tags", ["length_pad_3"])
        fill_target_tags = config_list(config, "fillTargetTags", ["chasm"])
        fill_result_kind = config.get("fillResultKind", "bridge")
        sync_post_kind = config.get("syncPostKind", "sync_post")
        sync_arm_kind = config.get("syncArmKind", "sync_arm")
        rev_post_kind = config.get("reversePostKind", "rev_post")
        rev_arm_kind = config.get("reverseArmKind", "rev_arm")
        extended_len = int(config.get("extendedLength", 2))

        def _has_any_tag(ent: Entity | None, tags: list[str]) -> bool:
            return ent is not None and any(game.has_tag(ent.kind, str(t)) for t in tags)

        if action_id == carry_act:
            if obstacle_layer is None:
                return [ev.action_vetoed()]
            if not is_loaded:
                obj = obstacle_layer.get(tip_pos)
                if obj is None or obj.kind != core_kind:
                    return [ev.action_vetoed()]
                if loaded_tip_kind not in game.entity_kinds:
                    return [ev.action_vetoed()]
                obstacle_layer.set(tip_pos, None)
                next_params = dict(tip_ent.params)
                if obj.params:
                    next_params[_CARGO_PARAMS] = dict(obj.params)
                actor_layer.set(tip_pos, Entity(loaded_tip_kind, next_params))
                return [] if self._settle_key_gates(state, game) else [ev.action_vetoed()]
            else:
                ground_at_tip = ground_layer.get(tip_pos) if ground_layer else None
                if _has_any_tag(ground_at_tip, no_anchor_tags):
                    return [ev.action_vetoed()]
                if obstacle_layer.get(tip_pos) is not None:
                    return [ev.action_vetoed()]
                if core_kind not in game.entity_kinds:
                    return [ev.action_vetoed()]
                tip_params = dict(tip_ent.params)
                cargo_params = tip_params.pop(_CARGO_PARAMS, {})
                obstacle_layer.set(tip_pos, Entity(
                    core_kind, dict(cargo_params) if isinstance(cargo_params, dict) else {},
                ))
                actor_layer.set(tip_pos, Entity(tip_kind, tip_params))
                return [] if self._settle_key_gates(state, game) else [ev.action_vetoed()]

        if action_id == swap_act:
            if is_loaded:
                return [ev.action_vetoed()]
            ground_at_tip = ground_layer.get(tip_pos) if ground_layer else None
            if _has_any_tag(ground_at_tip, no_anchor_tags):
                variable = config.get('unsafeAnchorVariable')
                if not isinstance(variable, str) or not variable:
                    return [ev.action_vetoed()]
                state.variables[variable] = 1
            actor_layer.set(anchor_pos, tip_ent)
            actor_layer.set(tip_pos, anchor_ent)
            return []

        dx = tip_pos.x - anchor_pos.x
        dy = tip_pos.y - anchor_pos.y

        if dx and dy:
            return [ev.action_vetoed()]

        if action_id == len_act:
            ground_at_anchor = ground_layer.get(anchor_pos) if ground_layer else None
            is_pad3 = _has_any_tag(ground_at_anchor, length_pad3_tags)
            is_pad2 = _has_any_tag(ground_at_anchor, length_pad_tags)
            if not is_pad2 and not is_pad3:
                return [ev.action_vetoed()]
            cur_len = abs(dx) + abs(dy)
            if is_pad3:
                new_len = 1 if cur_len == 3 else 3
            else:
                new_len = extended_len if cur_len == 1 else 1
            ux, uy = _sign(dx), _sign(dy)
            new_tip = Pos(anchor_pos.x + ux * new_len, anchor_pos.y + uy * new_len)
            if (new_len < 1 or not state.board.is_in_bounds(new_tip)
                    or (new_tip != tip_pos and actor_layer.get(new_tip) is not None)):
                return [ev.action_vetoed()]
            if obstacle_layer is not None:
                for step in range(cur_len + 1, new_len + 1):
                    check_pos = Pos(anchor_pos.x + ux * step, anchor_pos.y + uy * step)
                    obs = obstacle_layer.get(check_pos)
                    if _has_any_tag(obs, blocked_tags) or _has_any_tag(obs, pushable_tags):
                        return [ev.action_vetoed()]
                obs_dest = obstacle_layer.get(new_tip)
                if _has_any_tag(obs_dest, blocked_tags) or _has_any_tag(obs_dest, pushable_tags):
                    return [ev.action_vetoed()]
            actor_layer.set(tip_pos, None)
            actor_layer.set(new_tip, tip_ent)
            return []

        # Pivot CW or CCW
        is_cw = action_id == pivot_cw
        ndx, ndy = (-dy, dx) if is_cw else (dy, -dx)
        new_tip = Pos(anchor_pos.x + ndx, anchor_pos.y + ndy)
        if not state.board.is_in_bounds(new_tip) or actor_layer.get(new_tip) is not None:
            return [ev.action_vetoed()]

        events = []
        if obstacle_layer is not None:
            contact_event = None

            def rotating_contact(entity, position, *, arm_from=None, arm_pivot=None):
                nonlocal contact_event
                variable = config.get('rotatingContactVariable')
                if entity is not None and entity.kind in (sync_arm_kind, rev_arm_kind) and isinstance(variable, str) and variable:
                    state.variables[variable] = 1
                    motions = []
                    if position == new_tip or arm_from is not None:
                        motions.append({"layer": actor_layer_id, "from": tip_pos,
                                        "to": new_tip, "pivot": anchor_pos})
                    if arm_from is not None:
                        motions.append({"layer": obstacle_layer_id, "from": arm_from,
                                        "to": position, "pivot": arm_pivot})
                    contact_event = {
                        "type": "rotating_arm_contact",
                        "position": position,
                        "impactPosition": position,
                        "motions": motions,
                    }
                    return True
                return False

            obs_dest = obstacle_layer.get(new_tip)
            if _has_any_tag(obs_dest, blocked_tags):
                if rotating_contact(obs_dest, new_tip):
                    return [contact_event]
                return [ev.action_vetoed()]
            if is_loaded and obs_dest is not None and obs_dest.kind == core_kind:
                return [ev.action_vetoed()]

            # Check swept quadrant cells
            x_min = min(anchor_pos.x, tip_pos.x, new_tip.x)
            x_max = max(anchor_pos.x, tip_pos.x, new_tip.x)
            y_min = min(anchor_pos.y, tip_pos.y, new_tip.y)
            y_max = max(anchor_pos.y, tip_pos.y, new_tip.y)
            for yy in range(y_min, y_max + 1):
                for xx in range(x_min, x_max + 1):
                    p = Pos(xx, yy)
                    if p == anchor_pos or p == tip_pos or p == new_tip:
                        continue
                    sweep_variable = config.get('sweepHazardVariable')
                    sweep_tags = config_list(config, 'sweepHazardTags', [])
                    tile = ground_layer.get(p) if ground_layer else None
                    if isinstance(sweep_variable, str) and sweep_variable and _has_any_tag(tile, sweep_tags):
                        state.variables[sweep_variable] = 1
                        return []
                    obs = obstacle_layer.get(p)
                    if _has_any_tag(obs, blocked_tags) or _has_any_tag(obs, pushable_tags):
                        if rotating_contact(obs, p):
                            return [contact_event]
                        return [ev.action_vetoed()]

            # Tangential push if landing on pushable
            push_dest = None
            fills_ground = False
            if _has_any_tag(obs_dest, pushable_tags):
                if is_loaded:
                    return [ev.action_vetoed()]
                push_dest = Pos(new_tip.x - _sign(dx), new_tip.y - _sign(dy))
                if not state.board.is_in_bounds(push_dest) or push_dest == anchor_pos:
                    return [ev.action_vetoed()]
                obs_beyond = obstacle_layer.get(push_dest)
                if (_has_any_tag(obs_beyond, blocked_tags)
                        or _has_any_tag(obs_beyond, pushable_tags)
                        or (config.get("keyGateLinks") and obs_beyond is not None
                            and obs_beyond.kind == config.get("keyGateOpenKind", "gate_open"))):
                    return [ev.action_vetoed()]
                ground_beyond = ground_layer.get(push_dest) if ground_layer else None
                fills_ground = (
                    ground_layer is not None
                    and _has_any_tag(ground_beyond, fill_target_tags)
                    and isinstance(fill_result_kind, str)
                    and fill_result_kind in game.entity_kinds
                )
                if obs_beyond is not None and not fills_ground:
                    return [ev.action_vetoed()]

            # Rotate synced (+90) and reverse (-90) gate arms
            def _plan_rot(post_k: str, arm_k: str, cw_flag: bool):
                posts = [p for p, e in obstacle_layer.entries() if e.kind == post_k]
                arms = [(p, e) for p, e in obstacle_layer.entries() if e.kind == arm_k]
                moves: list[tuple[Pos, Pos, Entity | None]] = []
                for arm_pos, arm_ent in arms:
                    post_pos = next(
                        (pp for pp in posts if abs(arm_pos.x - pp.x) + abs(arm_pos.y - pp.y) == 1),
                        None,
                    )
                    if post_pos is None:
                        continue
                    sdx, sdy = arm_pos.x - post_pos.x, arm_pos.y - post_pos.y
                    sndx, sndy = (-sdy, sdx) if cw_flag else (sdy, -sdx)
                    new_arm = Pos(post_pos.x + sndx, post_pos.y + sndy)
                    if not state.board.is_in_bounds(new_arm):
                        return None
                    if new_arm == anchor_pos or new_arm == new_tip:
                        if rotating_contact(arm_ent, new_arm, arm_from=arm_pos, arm_pivot=post_pos):
                            return []
                        return None
                    obs_arm = (obs_dest if new_arm == push_dest and not fills_ground
                               else obstacle_layer.get(new_arm))
                    if config.get('rotatingArmsConsumePushables') is True and _has_any_tag(obs_arm, pushable_tags):
                        moves.append((arm_pos, new_arm, None))
                        continue
                    if obs_arm is not None and obs_arm.kind != arm_k:
                        return None
                    moves.append((arm_pos, new_arm, arm_ent))
                return moves

            sync_moves = _plan_rot(sync_post_kind, sync_arm_kind, is_cw)
            if sync_moves is None:
                return [ev.action_vetoed()]
            if contact_event is not None:
                return [contact_event]
            rev_moves = _plan_rot(rev_post_kind, rev_arm_kind, not is_cw)
            if rev_moves is None:
                return [ev.action_vetoed()]

            if contact_event is not None:
                return [contact_event]
            moves = sync_moves + rev_moves
            sources = {old_p for old_p, _, _ in moves}
            if len(sources) != len(moves) or len({new_p for _, new_p, _ in moves}) != len(moves):
                return [ev.action_vetoed()]
            if any(obstacle_layer.get(new_p) is not None and new_p not in sources
                   and ent is not None for _, new_p, ent in moves):
                return [ev.action_vetoed()]

            if push_dest is not None:
                obstacle_layer.set(new_tip, None)
                if fills_ground:
                    ground_layer.set(push_dest, Entity(fill_result_kind))
                else:
                    obstacle_layer.set(push_dest, obs_dest)
            for old_p, _, _ in moves:
                obstacle_layer.set(old_p, None)
            for _, new_p, ent in moves:
                obstacle_layer.set(new_p, ent)
                if ent is None:
                    events.append({"type": "rotating_arm_crate_impact", "position": new_p})

        actor_layer.set(tip_pos, None)
        actor_layer.set(new_tip, tip_ent)
        return events
