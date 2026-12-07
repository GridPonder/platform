"""Unit tests for the generic rigid_pivot system."""
from __future__ import annotations

import unittest
from engines.python._game_def import GameDef
from engines.python._turn_engine import TurnEngine
from engines.python._models import Pos


def _make_game() -> GameDef:
    return GameDef.from_dict(
        {
            "layers": [
                {"id": "ground", "occupancy": "exactly_one", "default": "floor"},
                {"id": "objects", "occupancy": "zero_or_one"},
                {"id": "actors", "occupancy": "zero_or_one"},
            ],
            "entityKinds": {
                "floor": {"layer": "ground", "tags": ["walkable"], "symbol": "."},
                "chasm": {"layer": "ground", "tags": ["chasm"], "symbol": "~"},
                "bridge": {"layer": "ground", "tags": ["walkable"], "symbol": "="},
                "pad": {"layer": "ground", "tags": ["walkable", "length_pad"], "symbol": "G"},
                "wall": {"layer": "objects", "tags": ["solid"], "symbol": "#"},
                "crate": {"layer": "objects", "tags": ["pushable"], "symbol": "C"},
                "anchor": {"layer": "actors", "tags": ["actor"], "symbol": "A"},
                "tip": {"layer": "actors", "tags": ["actor"], "symbol": "F"},
            },
            "actions": [
                {"id": "pivot_cw", "label": "CW", "params": []},
                {"id": "pivot_ccw", "label": "CCW", "params": []},
                {"id": "swap_ends", "label": "Swap", "params": []},
                {"id": "toggle_length", "label": "Len", "params": []},
            ],
            "systems": [
                {
                    "id": "rp",
                    "type": "rigid_pivot",
                    "config": {
                        "actorLayer": "actors",
                        "anchorKind": "anchor",
                        "tipKind": "tip",
                        "obstacleLayer": "objects",
                        "groundLayer": "ground",
                        "blockedByTags": ["solid"],
                        "pushableTags": ["pushable"],
                        "noAnchorTags": ["chasm"],
                        "lengthPadTags": ["length_pad"],
                        "fillTargetTags": ["chasm"],
                        "fillResultKind": "bridge",
                        "extendedLength": 2,
                    },
                }
            ],
            "rules": [],
        },
        id="rigid_pivot_test",
    )


class TestRigidPivot(unittest.TestCase):
    def test_sweep_hazards_work_with_and_without_an_obstacle_layer(self):
        for has_objects in (True, False):
            with self.subTest(has_objects=has_objects):
                game = _make_game()
                if not has_objects:
                    game.layers = [layer for layer in game.layers if layer["id"] != "objects"]
                game.systems[0]["config"].update(
                    sweepHazardTags=["chasm"], sweepHazardVariable="contact",
                )
                engine = TurnEngine(game, {
                    "id": "sweep",
                    "board": {"size": [3, 3], "layers": {
                        "ground": {"format": "sparse", "entries": [
                            {"position": [2, 2], "kind": "chasm"},
                        ]},
                        "actors": {"format": "sparse", "entries": [
                            {"position": [1, 1], "kind": "anchor"},
                            {"position": [2, 1], "kind": "tip"},
                        ]},
                    }},
                    "goals": [],
                })
                self.assertTrue(engine.execute_turn("pivot_cw").accepted)
                self.assertEqual(engine.state.variables["contact"], 1)
                self.assertEqual(engine.state.board.get_entity("actors", Pos(2, 1)).kind, "tip")

    def test_pivot_cannot_overwrite_an_actor_or_carryable(self):
        game = _make_game()
        game.entity_kinds.update({
            "other_actor": {"layer": "actors", "tags": []},
            "core": {"layer": "objects", "tags": []},
        })
        for layer, entries in (
            ("actors", [{"position": [2, 2], "kind": "other_actor"}]),
            ("objects", [{"position": [2, 2], "kind": "crate"},
                         {"position": [1, 2], "kind": "core"}]),
        ):
            with self.subTest(layer=layer):
                layers = {
                    "actors": {"format": "sparse", "entries": [
                        {"position": [2, 1], "kind": "anchor"},
                        {"position": [3, 1], "kind": "tip"},
                    ]},
                    "objects": {"format": "sparse", "entries": []},
                }
                layers[layer]["entries"].extend(entries)
                engine = TurnEngine(game, {
                    "id": "occupied", "board": {"size": [5, 4], "layers": layers},
                    "goals": [],
                })
                self.assertFalse(engine.execute_turn("pivot_cw").accepted)
                for entry in entries:
                    entity = engine.state.board.get_entity(layer, Pos(*entry["position"]))
                    self.assertEqual(entity.kind, entry["kind"])

    def test_nonterminal_contact_leaves_board_intact_and_allows_next_pivot(self):
        game = _make_game()
        game.entity_kinds.update({
            "sync_post": {"layer": "objects", "tags": ["solid"]},
            "sync_arm": {"layer": "objects", "tags": ["solid"]},
        })
        game.systems[0]["config"]["rotatingContactVariable"] = "contact"
        engine = TurnEngine(game, {
            "id": "contact_then_clear",
            "board": {"size": [6, 5], "layers": {
                "actors": {"format": "sparse", "entries": [
                    {"position": [2, 2], "kind": "anchor"},
                    {"position": [3, 2], "kind": "tip"},
                ]},
                "objects": {"format": "sparse", "entries": [
                    {"position": [2, 3], "kind": "crate"},
                    {"position": [1, 2], "kind": "sync_post"},
                    {"position": [1, 1], "kind": "sync_arm"},
                ]},
            }},
            "goals": [],
        })
        self.assertTrue(engine.execute_turn("pivot_cw").accepted)
        self.assertEqual(engine.state.variables["contact"], 1)
        self.assertEqual(engine.state.board.get_entity("objects", Pos(2, 3)).kind, "crate")
        self.assertEqual(engine.state.board.get_entity("actors", Pos(3, 2)).kind, "tip")
        self.assertTrue(engine.execute_turn("pivot_ccw").accepted)
        self.assertEqual(engine.state.board.get_entity("actors", Pos(2, 1)).kind, "tip")

    def test_unsafe_anchor_can_lose_instead_of_veto_without_affecting_tip(self):
        for enabled in (False, True):
            game = _make_game()
            if enabled: game.systems[0]['config']['unsafeAnchorVariable'] = 'unstable'
            level = {'id':'unsafe_anchor','board':{'size':[3,3],'layers':{
                'ground':{'format':'sparse','entries':[{'position':[1,2],'kind':'chasm'}]},
                'actors':{'format':'sparse','entries':[{'position':[1,1],'kind':'anchor'},{'position':[2,1],'kind':'tip'}]}}},
                'state':{'variables':{'unstable':0}},'goals':[],
                'loseConditions':[{'type':'variable_threshold','config':{'variable':'unstable','target':1,'comparison':'gte'}}]}
            engine = TurnEngine(game,level)
            result = engine.execute_turn('pivot_cw')
            self.assertTrue(result.accepted and not result.is_lost)
            self.assertEqual(engine.state.variables['unstable'],0)
            result = engine.execute_turn('swap_ends')
            self.assertEqual(result.accepted,enabled)
            self.assertEqual(result.is_lost,enabled)
            if enabled:
                self.assertEqual(engine.state.board.get_entity('actors',Pos(1,2)).kind,'anchor')
                self.assertTrue(engine.undo())
                self.assertEqual(engine.state.variables['unstable'],0)
                self.assertFalse(engine.is_lost)

    def test_hazard_landing_loses_for_plain_and_loaded_tip(self):
        for kind in ('tip', 'tip_loaded'):
            game = _make_game()
            game.entity_kinds['tip_loaded'] = {'layer': 'actors', 'tags': ['actor'], 'symbol': 'L'}
            game.systems[0]['config'].update(hazardTags=['chasm'], hazardVariable='contacts')
            level = {'id': 'contact', 'board': {'size': [4,4], 'layers': {
                'ground': {'format':'sparse','entries':[{'position':[1,2],'kind':'chasm'}]},
                'actors': {'format':'sparse','entries':[{'position':[1,1],'kind':'anchor'}, {'position':[2,1],'kind':kind}]}}},
                'state':{}, 'goals':[], 'loseConditions':[{'type':'variable_threshold','config':{'variable':'contacts','target':1,'comparison':'gte'}}]}
            engine = TurnEngine(game, level)
            self.assertEqual(engine.state.variables['contacts'], 0)
            result = engine.execute_turn('pivot_cw')
            self.assertTrue(result.accepted and result.is_lost)
            self.assertEqual(engine.state.variables['contacts'], 1)
            self.assertTrue(engine.undo())
            self.assertEqual(engine.state.variables['contacts'], 0)
            self.assertFalse(engine.is_lost)

    def test_hazards_check_landings_not_spanned_or_swept_cells(self):
        game = _make_game()
        game.systems[0]['config'].update(hazardTags=['chasm'], hazardVariable='contacts')
        level = {'id':'span','board':{'size':[4,4],'layers':{
            'ground':{'format':'sparse','entries':[{'position':[1,1],'kind':'chasm'},{'position':[1,2],'kind':'chasm'}]},
            'actors':{'format':'sparse','entries':[{'position':[0,1],'kind':'anchor'},{'position':[2,1],'kind':'tip'}]}}},'state':{},'goals':[]}
        engine = TurnEngine(game, level)
        self.assertEqual(engine.state.variables['contacts'], 0)
        self.assertTrue(engine.execute_turn('pivot_cw').accepted)
        self.assertEqual(engine.state.variables['contacts'], 0)

    def test_length_change_can_land_on_hazard_and_lose(self):
        game = _make_game()
        game.systems[0]['config'].update(hazardTags=['chasm'], hazardVariable='contacts')
        level = {'id':'extend_contact','board':{'size':[4,3],'layers':{
            'ground':{'format':'sparse','entries':[{'position':[0,1],'kind':'pad'},{'position':[2,1],'kind':'chasm'}]},
            'actors':{'format':'sparse','entries':[{'position':[0,1],'kind':'anchor'},{'position':[1,1],'kind':'tip'}]}}},'state':{},'goals':[],
            'loseConditions':[{'type':'variable_threshold','config':{'variable':'contacts','target':1,'comparison':'gte'}}]}
        engine = TurnEngine(game, level)
        self.assertTrue(engine.execute_turn('toggle_length').is_lost)

    def test_omitting_hazard_config_keeps_safe_hovering(self):
        game = _make_game()
        level = {'id':'legacy_hover','board':{'size':[3,3],'layers':{
            'ground':{'format':'sparse','entries':[{'position':[1,2],'kind':'chasm'}]},
            'actors':{'format':'sparse','entries':[{'position':[1,1],'kind':'anchor'},{'position':[2,1],'kind':'tip'}]}}},'state':{},'goals':[]}
        engine = TurnEngine(game,level)
        result = engine.execute_turn('pivot_cw')
        self.assertTrue(result.accepted and not result.is_lost)
        self.assertNotIn('contacts',engine.state.variables)

    def test_key_gate_opens_on_load_and_relocks_when_key_is_taken(self):
        game = _make_game()
        game.entity_kinds.update({
            'core': {'layer': 'objects', 'tags': []},
            'tip_loaded': {'layer': 'actors', 'tags': ['actor']},
            'gate_closed': {'layer': 'objects', 'tags': ['solid']},
            'gate_open': {'layer': 'objects', 'tags': []},
        })
        game.actions.append({'id': 'grab_drop'})
        game.systems[0]['config']['keyGateLinks'] = [{'socket': [1, 1], 'cells': [[3, 1]]}]
        level = {'id': 'key_gate', 'board': {'size': [5, 4], 'layers': {
            'objects': {'format': 'sparse', 'entries': [
                {'position': [1, 1], 'kind': 'core'},
                {'position': [3, 1], 'kind': 'gate_closed', 'label': 'A'}]},
            'actors': {'format': 'sparse', 'entries': [
                {'position': [1, 2], 'kind': 'anchor'},
                {'position': [1, 1], 'kind': 'tip'}]}}}, 'state': {}, 'goals': []}
        engine = TurnEngine(game, level)
        self.assertEqual(engine.state.board.get_entity('objects', Pos(3, 1)).kind, 'gate_open')
        self.assertTrue(engine.execute_turn('grab_drop').accepted)
        gate = engine.state.board.get_entity('objects', Pos(3, 1))
        self.assertEqual((gate.kind, gate.params['label']), ('gate_closed', 'A'))
        self.assertTrue(engine.execute_turn('grab_drop').accepted)
        self.assertEqual(engine.state.board.get_entity('objects', Pos(3, 1)).kind, 'gate_open')

    def test_key_pickup_cannot_close_gate_on_foot_or_arm(self):
        game = _make_game()
        game.entity_kinds.update({
            'core': {'layer': 'objects', 'tags': []},
            'tip_loaded': {'layer': 'actors', 'tags': ['actor']},
            'gate_closed': {'layer': 'objects', 'tags': ['solid']},
            'gate_open': {'layer': 'objects', 'tags': []},
        })
        game.actions.append({'id': 'grab_drop'})
        game.systems[0]['config']['keyGateLinks'] = [{'socket': [1, 1], 'cells': [[2, 1]]}]
        for anchor_x in (2, 3):
            level = {'id': 'blocked_close', 'board': {'size': [5, 4], 'layers': {
                'objects': {'format': 'sparse', 'entries': [
                    {'position': [1, 1], 'kind': 'core'},
                    {'position': [2, 1], 'kind': 'gate_closed'}]},
                'actors': {'format': 'sparse', 'entries': [
                    {'position': [anchor_x, 1], 'kind': 'anchor'},
                    {'position': [1, 1], 'kind': 'tip'}]}}}, 'state': {}, 'goals': []}
            engine = TurnEngine(game, level)
            before = engine.state.to_key()
            self.assertFalse(engine.execute_turn('grab_drop').accepted)
            self.assertEqual(engine.state.to_key(), before)
            self.assertEqual(engine.state.action_count, 0)

    def test_swept_wall_veto_and_swap(self) -> None:
        game = _make_game()
        lvl = {
            "id": "t1",
            "board": {
                "size": [4, 4],
                "layers": {
                    "objects": {"format": "sparse", "entries": [{"position": [2, 1], "kind": "wall"}]},
                    "actors": {
                        "format": "sparse",
                        "entries": [
                            {"position": [1, 2], "kind": "anchor"},
                            {"position": [1, 1], "kind": "tip"},
                        ],
                    },
                },
            },
            "state": {},
            "goals": [],
        }
        eng = TurnEngine(game, lvl)
        # Pivot CW from (1,1) around (1,2) -> (2,2), swept corner is (2,1)? No, (1,1)->(2,2) sweeps (2,1) which is wall!
        res = eng.execute_turn("pivot_cw", {})
        self.assertFalse(res.accepted)
        # Swap ends works on solid floor
        res = eng.execute_turn("swap_ends", {})
        self.assertTrue(res.accepted)
        self.assertEqual(eng.state.board.get_entity("actors", Pos(1, 1)).kind, "anchor")
        self.assertEqual(eng.state.board.get_entity("actors", Pos(1, 2)).kind, "tip")

    def test_extend_over_chasm_and_crate_bridge(self) -> None:
        game = _make_game()
        lvl = {
            "id": "t2",
            "board": {
                "size": [5, 4],
                "layers": {
                    "ground": {
                        "format": "sparse",
                        "entries": [
                            {"position": [2, 1], "kind": "chasm"},
                            {"position": [1, 2], "kind": "pad"},
                        ],
                    },
                    "objects": {
                        "format": "sparse",
                        "entries": [{"position": [1, 1], "kind": "crate"}],
                    },
                    "actors": {
                        "format": "sparse",
                        "entries": [
                            {"position": [0, 2], "kind": "anchor"},
                            {"position": [0, 3], "kind": "tip"},
                        ],
                    },
                },
            },
            "state": {},
            "goals": [],
        }
        eng = TurnEngine(game, lvl)
        # Pivot CCW to (1,2) -> swap onto pad -> extend -> pivot CW into crate at (1,1)?
        self.assertTrue(eng.execute_turn("pivot_ccw", {}).accepted)
        self.assertTrue(eng.execute_turn("swap_ends", {}).accepted)
        # Tip is at (0,2), Anchor is at (1,2) on pad.
        # Pivot CW moves tip from (0,2) to (1,1) pushing crate East into chasm (2,1) -> bridge!
        self.assertTrue(eng.execute_turn("pivot_cw", {}).accepted)
        self.assertEqual(eng.state.board.get_entity("ground", Pos(2, 1)).kind, "bridge")
        self.assertIsNone(eng.state.board.get_entity("objects", Pos(1, 1)))

    def test_hazard_actor_kinds_loaded_tip_only(self) -> None:
        game = _make_game()
        game.entity_kinds.update({
            "core": {"layer": "objects", "tags": []},
            "tip_loaded": {"layer": "actors", "tags": ["actor"]},
        })
        game.actions.append({"id": "grab_drop"})
        game.systems[0]["config"].update({
            "hazardTags": ["length_pad"],
            "hazardVariable": "alarm",
            "hazardActorKinds": ["tip_loaded"],
        })
        lvl = {
            "id": "alarm_test",
            "board": {
                "size": [4, 4],
                "layers": {
                    "ground": {"format": "sparse", "entries": [{"position": [2, 1], "kind": "pad"}]},
                    "objects": {"format": "sparse", "entries": [{"position": [1, 2], "kind": "core"}]},
                    "actors": {"format": "sparse", "entries": [
                        {"position": [1, 1], "kind": "anchor"},
                        {"position": [1, 2], "kind": "tip"},
                    ]},
                },
            },
            "state": {},
            "goals": [],
            "loseConditions": [{"type": "variable_threshold", "config": {"variable": "alarm", "target": 1, "comparison": "gte"}}],
        }
        eng = TurnEngine(game, lvl)
        r1 = eng.execute_turn("pivot_ccw", {})
        self.assertTrue(r1.accepted and not r1.is_lost)
        r2 = eng.execute_turn("swap_ends", {})
        self.assertTrue(r2.accepted and not r2.is_lost)
        self.assertTrue(eng.execute_turn("swap_ends", {}).accepted)
        self.assertTrue(eng.execute_turn("pivot_cw", {}).accepted)
        self.assertTrue(eng.execute_turn("grab_drop", {}).accepted)
        r_loss = eng.execute_turn("pivot_ccw", {})
        self.assertTrue(r_loss.accepted and r_loss.is_lost)

        eng_pickup = TurnEngine(game, {
            "id": "alarm_pickup",
            "board": {
                "size": [4, 4],
                "layers": {
                    "ground": {"format": "sparse", "entries": [{"position": [2, 1], "kind": "pad"}]},
                    "objects": {"format": "sparse", "entries": [{"position": [2, 1], "kind": "core"}]},
                    "actors": {"format": "sparse", "entries": [
                        {"position": [1, 1], "kind": "anchor"},
                        {"position": [2, 1], "kind": "tip"},
                    ]},
                },
            },
            "state": {},
            "goals": [],
            "loseConditions": [{"type": "variable_threshold", "config": {"variable": "alarm", "target": 1, "comparison": "gte"}}],
        })
        r_pickup = eng_pickup.execute_turn("grab_drop", {})
        self.assertTrue(r_pickup.accepted and r_pickup.is_lost)

        eng_span = TurnEngine(game, {
            "id": "alarm_span",
            "board": {
                "size": [4, 4],
                "layers": {
                    "ground": {"format": "sparse", "entries": [{"position": [1, 1], "kind": "pad"}]},
                    "actors": {"format": "sparse", "entries": [
                        {"position": [0, 1], "kind": "anchor"},
                        {"position": [2, 1], "kind": "tip_loaded"},
                    ]},
                },
            },
            "state": {},
            "goals": [],
            "loseConditions": [{"type": "variable_threshold", "config": {"variable": "alarm", "target": 1, "comparison": "gte"}}],
        })
        self.assertEqual(eng_span.state.variables["alarm"], 0)

    def test_carry_hides_internal_cargo_params_in_text_renderer(self):
        from engines.python import text_renderer

        game = _make_game()
        game.entity_kinds.update({
            "core": {"layer": "objects", "tags": [], "symbol": "K"},
            "tip_loaded": {"layer": "actors", "tags": ["actor"], "symbol": "L"},
        })
        game.actions.append({"id": "grab_drop", "label": "Grab", "params": []})
        for label in (None, "alpha"):
            entry = {"position": [2, 1], "kind": "core"}
            if label is not None:
                entry["label"] = label
            eng = TurnEngine(game, {
                "id": f"cargo_render_{label}",
                "board": {
                    "size": [4, 4],
                    "layers": {
                        "objects": {"format": "sparse", "entries": [entry]},
                        "actors": {"format": "sparse", "entries": [
                            {"position": [1, 1], "kind": "anchor"},
                            {"position": [2, 1], "kind": "tip"},
                        ]},
                    },
                },
                "state": {},
                "goals": [],
            })
            self.assertTrue(eng.execute_turn("grab_drop", {}).accepted)
            tip = eng.state.board.get_entity("actors", Pos(2, 1))
            if label is None:
                self.assertEqual(tip.params, {})
            rendered = text_renderer.render(eng.state, game)
            self.assertNotIn("__rigid_pivot_cargo_params", rendered)
            self.assertTrue(eng.execute_turn("grab_drop", {}).accepted)
            dropped = eng.state.board.get_entity("objects", Pos(2, 1))
            self.assertEqual(dropped.params.get("label"), label)


if __name__ == "__main__":
    unittest.main()
