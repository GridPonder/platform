import 'dart:math' as math;

import '../engine/game_system.dart';
import '../models/entity.dart';
import '../models/event.dart';
import '../models/game_action.dart';
import '../models/game_definition.dart';
import '../models/game_state.dart';
import '../models/position.dart';

int _sign(int v) => v > 0 ? 1 : (v < 0 ? -1 : 0);

const _cargoParams = '__rigid_pivot_cargo_params';

/// Generic 2-node hinged arm with swept-quadrant collision, end swapping,
/// length toggling (2 and 3), tangential crate pushing, core carry/drop,
/// and synced/reverse rotating gate arms.
class RigidPivotSystem extends GameSystem {
  const RigidPivotSystem({required super.id}) : super(type: 'rigid_pivot');

  bool _settleKeyGates(LevelState state, GameDefinition game) {
    final config = game.systemConfig(id, {});
    final links = config['keyGateLinks'] as List? ?? const [];
    if (links.isEmpty) return true;
    final objects = state.board.layers[config['obstacleLayer'] ?? 'objects'];
    final actors = state.board.layers[config['actorLayer'] ?? 'actors'];
    if (objects == null || actors == null) return false;
    final closed = config['keyGateClosedKind'] as String? ?? 'gate_closed';
    final opened = config['keyGateOpenKind'] as String? ?? 'gate_open';
    if (!game.entityKinds.containsKey(closed) ||
        !game.entityKinds.containsKey(opened)) return false;
    final ends = [
      for (final entry in actors.entries())
        if ([
          config['anchorKind'] ?? 'anchor',
          config['tipKind'] ?? 'tip',
          config['loadedTipKind'] ?? 'tip_loaded'
        ].contains(entry.value.kind))
          entry.key
    ];
    final occupied = ends.toSet();
    if (ends.length == 2) {
      final a = ends[0], b = ends[1];
      final dx = _sign(b.x - a.x), dy = _sign(b.y - a.y);
      for (var i = 0; i <= (b.x - a.x).abs() + (b.y - a.y).abs(); i++) {
        occupied.add(Position(a.x + dx * i, a.y + dy * i));
      }
    }
    final planned = <(Position, EntityInstance, String)>[];
    for (final link in links) {
      final key = objects.getAt(Position.fromJson(link['socket']));
      final isOpen = key?.kind == (config['coreKind'] ?? 'core');
      for (final raw in link['cells'] as List) {
        final pos = Position.fromJson(raw);
        final gate = objects.getAt(pos);
        if (gate == null || (gate.kind != closed && gate.kind != opened))
          return false;
        if (!isOpen && occupied.contains(pos)) return false;
        planned.add((pos, gate, isOpen ? opened : closed));
      }
    }
    for (final (pos, gate, kind) in planned) {
      if (gate.kind != kind)
        objects.setAt(pos, EntityInstance(kind, Map.from(gate.params)));
    }
    return true;
  }

  @override
  List<GameEvent> executeLoadSettle(LevelState state, GameDefinition game) {
    _settleKeyGates(state, game);
    return const [];
  }

  @override
  void executeDeriveState(LevelState state, GameDefinition game) {
    final config = game.systemConfig(id, {});
    final variable = config['hazardVariable'];
    final rawTags = config['hazardTags'];
    if (variable is! String ||
        variable.isEmpty ||
        rawTags is! List ||
        rawTags.isEmpty) return;
    final actors = state.board.layers[config['actorLayer'] ?? 'actors'];
    final ground = state.board.layers[config['groundLayer'] ?? 'ground'];
    final rawActorKinds = config['hazardActorKinds'];
    final kinds = rawActorKinds is List && rawActorKinds.isNotEmpty
        ? {
            for (final k in rawActorKinds)
              if (k is String && k.isNotEmpty) k
          }
        : {
            config['anchorKind'] ?? 'anchor',
            config['tipKind'] ?? 'tip',
            config['loadedTipKind'] ?? 'tip_loaded',
          };
    state.variables[variable] = actors == null || ground == null
        ? 0
        : actors.entries().where((entry) {
            final tile = state.board
                .getEntity(config['groundLayer'] ?? 'ground', entry.key);
            return kinds.contains(entry.value.kind) &&
                tile != null &&
                rawTags
                    .any((tag) => tag is String && game.hasTag(tile.kind, tag));
          }).length;
  }

  @override
  List<GameEvent> executeActionResolution(
    GameAction action,
    LevelState state,
    GameDefinition game,
  ) {
    final config = game.systemConfig(id, {});
    final actionId = action.actionId;
    final pivotCw = config['pivotCwAction'] is String
        ? config['pivotCwAction'] as String
        : 'pivot_cw';
    final pivotCcw = config['pivotCcwAction'] is String
        ? config['pivotCcwAction'] as String
        : 'pivot_ccw';
    final swapAct = config['swapAction'] is String
        ? config['swapAction'] as String
        : 'swap_ends';
    final lenAct = config['toggleLengthAction'] is String
        ? config['toggleLengthAction'] as String
        : 'toggle_length';
    final carryAct = config['carryAction'] is String
        ? config['carryAction'] as String
        : 'grab_drop';

    if (actionId != pivotCw &&
        actionId != pivotCcw &&
        actionId != swapAct &&
        actionId != lenAct &&
        actionId != carryAct) {
      return const [];
    }

    final actorLayerId = config['actorLayer'] is String
        ? config['actorLayer'] as String
        : 'actors';
    final obstacleLayerId = config['obstacleLayer'] is String
        ? config['obstacleLayer'] as String
        : 'objects';
    final groundLayerId = config['groundLayer'] is String
        ? config['groundLayer'] as String
        : 'ground';
    final anchorKind = config['anchorKind'] is String
        ? config['anchorKind'] as String
        : 'anchor';
    final tipKind =
        config['tipKind'] is String ? config['tipKind'] as String : 'tip';
    final loadedTipKind = config['loadedTipKind'] is String
        ? config['loadedTipKind'] as String
        : 'tip_loaded';
    final coreKind =
        config['coreKind'] is String ? config['coreKind'] as String : 'core';

    final actorLayer = state.board.layers[actorLayerId];
    if (actorLayer == null) return [GameEvent.actionVetoed()];

    Position? anchorPos;
    EntityInstance? anchorEnt;
    Position? tipPos;
    EntityInstance? tipEnt;
    for (final entry in actorLayer.entries()) {
      if (entry.value.kind == anchorKind && anchorPos == null) {
        anchorPos = entry.key;
        anchorEnt = entry.value;
      } else if ((entry.value.kind == tipKind ||
              entry.value.kind == loadedTipKind) &&
          tipPos == null) {
        tipPos = entry.key;
        tipEnt = entry.value;
      }
    }
    if (anchorPos == null ||
        tipPos == null ||
        anchorEnt == null ||
        tipEnt == null) {
      return [GameEvent.actionVetoed()];
    }

    final isLoaded = tipEnt.kind == loadedTipKind;
    final obstacleLayer = state.board.layers[obstacleLayerId];
    final groundLayer = state.board.layers[groundLayerId];

    List<String> strList(String key, List<String> fallback) {
      final raw = config[key];
      if (raw is List) return raw.map((e) => e.toString()).toList();
      return fallback;
    }

    final blockedTags = strList('blockedByTags', const ['solid']);
    final pushableTags = strList('pushableTags', const ['pushable']);
    final noAnchorTags = strList('noAnchorTags', const ['chasm']);
    final lengthPadTags = strList('lengthPadTags', const ['length_pad']);
    final lengthPad3Tags = strList('lengthPad3Tags', const ['length_pad_3']);
    final fillTargetTags = strList('fillTargetTags', const ['chasm']);
    final fillResultKind = config['fillResultKind'] is String
        ? config['fillResultKind'] as String
        : 'bridge';
    final syncPostKind = config['syncPostKind'] is String
        ? config['syncPostKind'] as String
        : 'sync_post';
    final syncArmKind = config['syncArmKind'] is String
        ? config['syncArmKind'] as String
        : 'sync_arm';
    final revPostKind = config['reversePostKind'] is String
        ? config['reversePostKind'] as String
        : 'rev_post';
    final revArmKind = config['reverseArmKind'] is String
        ? config['reverseArmKind'] as String
        : 'rev_arm';
    final extendedLen = (config['extendedLength'] as num?)?.toInt() ?? 2;

    bool hasAnyTag(EntityInstance? ent, List<String> tags) =>
        ent != null && tags.any((t) => game.hasTag(ent.kind, t));

    if (actionId == carryAct) {
      if (obstacleLayer == null) return [GameEvent.actionVetoed()];
      if (!isLoaded) {
        final obj = obstacleLayer.getAt(tipPos);
        if (obj == null || obj.kind != coreKind) {
          return [GameEvent.actionVetoed()];
        }
        if (!game.entityKinds.containsKey(loadedTipKind)) {
          return [GameEvent.actionVetoed()];
        }
        obstacleLayer.setAt(tipPos, null);
        final nextParams = Map<String, dynamic>.of(tipEnt.params);
        if (obj.params.isNotEmpty) {
          nextParams[_cargoParams] = Map<String, dynamic>.of(obj.params);
        }
        actorLayer.setAt(tipPos, EntityInstance(loadedTipKind, nextParams));
        return _settleKeyGates(state, game)
            ? const []
            : [GameEvent.actionVetoed()];
      } else {
        final groundAtTip = groundLayer?.getAt(tipPos);
        if (hasAnyTag(groundAtTip, noAnchorTags)) {
          return [GameEvent.actionVetoed()];
        }
        if (obstacleLayer.getAt(tipPos) != null) {
          return [GameEvent.actionVetoed()];
        }
        if (!game.entityKinds.containsKey(coreKind)) {
          return [GameEvent.actionVetoed()];
        }
        final tipParams = Map<String, dynamic>.of(tipEnt.params);
        final cargoParams = tipParams.remove(_cargoParams);
        obstacleLayer.setAt(
          tipPos,
          EntityInstance(coreKind,
              cargoParams is Map ? Map<String, dynamic>.from(cargoParams) : {}),
        );
        actorLayer.setAt(tipPos, EntityInstance(tipKind, tipParams));
        return _settleKeyGates(state, game)
            ? const []
            : [GameEvent.actionVetoed()];
      }
    }

    if (actionId == swapAct) {
      if (isLoaded) return [GameEvent.actionVetoed()];
      final groundAtTip = groundLayer?.getAt(tipPos);
      if (hasAnyTag(groundAtTip, noAnchorTags)) {
        final variable = config['unsafeAnchorVariable'];
        if (variable is! String || variable.isEmpty) {
          return [GameEvent.actionVetoed()];
        }
        state.variables[variable] = 1;
      }
      actorLayer.setAt(anchorPos, tipEnt);
      actorLayer.setAt(tipPos, anchorEnt);
      return const [];
    }

    final dx = tipPos.x - anchorPos.x;
    final dy = tipPos.y - anchorPos.y;
    if (dx != 0 && dy != 0) return [GameEvent.actionVetoed()];

    if (actionId == lenAct) {
      final groundAtAnchor = groundLayer?.getAt(anchorPos);
      final isPad3 = hasAnyTag(groundAtAnchor, lengthPad3Tags);
      final isPad2 = hasAnyTag(groundAtAnchor, lengthPadTags);
      if (!isPad2 && !isPad3) {
        return [GameEvent.actionVetoed()];
      }
      final curLen = dx.abs() + dy.abs();
      final newLen =
          isPad3 ? (curLen == 3 ? 1 : 3) : (curLen == 1 ? extendedLen : 1);
      final ux = _sign(dx);
      final uy = _sign(dy);
      final newTip =
          Position(anchorPos.x + ux * newLen, anchorPos.y + uy * newLen);
      if (newLen < 1 ||
          !state.board.isInBounds(newTip) ||
          (newTip != tipPos && actorLayer.getAt(newTip) != null)) {
        return [GameEvent.actionVetoed()];
      }
      if (obstacleLayer != null) {
        if (newLen > curLen) {
          for (var step = curLen + 1; step <= newLen; step++) {
            final checkPos =
                Position(anchorPos.x + ux * step, anchorPos.y + uy * step);
            final obs = obstacleLayer.getAt(checkPos);
            if (hasAnyTag(obs, blockedTags) || hasAnyTag(obs, pushableTags)) {
              return [GameEvent.actionVetoed()];
            }
          }
        }
        final obsDest = obstacleLayer.getAt(newTip);
        if (hasAnyTag(obsDest, blockedTags) ||
            hasAnyTag(obsDest, pushableTags)) {
          return [GameEvent.actionVetoed()];
        }
      }
      actorLayer.setAt(tipPos, null);
      actorLayer.setAt(newTip, tipEnt);
      return const [];
    }

    // Pivot CW or CCW
    final isCw = actionId == pivotCw;
    final ndx = isCw ? -dy : dy;
    final ndy = isCw ? dx : -dx;
    final newTip = Position(anchorPos.x + ndx, anchorPos.y + ndy);
    if (!state.board.isInBounds(newTip) || actorLayer.getAt(newTip) != null) {
      return [GameEvent.actionVetoed()];
    }

    final events = <GameEvent>[];
    if (obstacleLayer != null) {
      GameEvent? contactEvent;
      bool rotatingContact(EntityInstance? entity, Position position,
          {Position? armFrom, Position? armPivot}) {
        final variable = config['rotatingContactVariable'];
        if (entity != null &&
            (entity.kind == syncArmKind || entity.kind == revArmKind) &&
            variable is String && variable.isNotEmpty) {
          state.variables[variable] = 1;
          contactEvent = GameEvent('rotating_arm_contact', {
            'position': position,
            'impactPosition': position,
            'motions': [
              if (position == newTip || armFrom != null)
                {
                  'layer': actorLayerId,
                  'from': tipPos,
                  'to': newTip,
                  'pivot': anchorPos,
                },
              if (armFrom != null)
                {
                  'layer': obstacleLayerId,
                  'from': armFrom,
                  'to': position,
                  'pivot': armPivot,
                },
            ],
          });
          return true;
        }
        return false;
      }
      final obsDest = obstacleLayer.getAt(newTip);
      if (hasAnyTag(obsDest, blockedTags)) {
        if (rotatingContact(obsDest, newTip)) return [contactEvent!];
        return [GameEvent.actionVetoed()];
      }
      if (isLoaded && obsDest != null && obsDest.kind == coreKind) {
        return [GameEvent.actionVetoed()];
      }

      // Check swept quadrant cells
      final xMin = math.min(anchorPos.x, math.min(tipPos.x, newTip.x));
      final xMax = math.max(anchorPos.x, math.max(tipPos.x, newTip.x));
      final yMin = math.min(anchorPos.y, math.min(tipPos.y, newTip.y));
      final yMax = math.max(anchorPos.y, math.max(tipPos.y, newTip.y));
      for (var yy = yMin; yy <= yMax; yy++) {
        for (var xx = xMin; xx <= xMax; xx++) {
          final p = Position(xx, yy);
          if (p == anchorPos || p == tipPos || p == newTip) continue;
          final sweepVariable = config['sweepHazardVariable'];
          final sweepTags = List<String>.from(config['sweepHazardTags'] as List? ?? const []);
          if (sweepVariable is String && sweepVariable.isNotEmpty &&
              hasAnyTag(groundLayer?.getAt(p), sweepTags)) {
            state.variables[sweepVariable] = 1;
            return const [];
          }
          final obs = obstacleLayer.getAt(p);
          if (hasAnyTag(obs, blockedTags) || hasAnyTag(obs, pushableTags)) {
            if (rotatingContact(obs, p)) return [contactEvent!];
            return [GameEvent.actionVetoed()];
          }
        }
      }

      // Tangential push if landing on pushable
      Position? pushDest;
      var fillsGround = false;
      if (hasAnyTag(obsDest, pushableTags)) {
        if (isLoaded) return [GameEvent.actionVetoed()];
        pushDest = Position(newTip.x - _sign(dx), newTip.y - _sign(dy));
        if (!state.board.isInBounds(pushDest) || pushDest == anchorPos) {
          return [GameEvent.actionVetoed()];
        }
        final obsBeyond = obstacleLayer.getAt(pushDest);
        final isOpenGate = (config['keyGateLinks'] as List? ?? const []).isNotEmpty &&
            obsBeyond?.kind == (config['keyGateOpenKind'] ?? 'gate_open');
        if (isOpenGate || hasAnyTag(obsBeyond, blockedTags) ||
            hasAnyTag(obsBeyond, pushableTags)) {
          return [GameEvent.actionVetoed()];
        }
        final groundBeyond = groundLayer?.getAt(pushDest);
        fillsGround = groundLayer != null &&
            hasAnyTag(groundBeyond, fillTargetTags) &&
            game.entityKinds.containsKey(fillResultKind);
        if (obsBeyond != null && !fillsGround) return [GameEvent.actionVetoed()];
      }

      List<(Position, Position, EntityInstance?)>? planRot(
          String postK, String armK, bool cwFlag) {
        final posts = <Position>[];
        final arms = <(Position, EntityInstance)>[];
        for (final entry in obstacleLayer.entries()) {
          if (entry.value.kind == postK) {
            posts.add(entry.key);
          } else if (entry.value.kind == armK) {
            arms.add((entry.key, entry.value));
          }
        }
        final moves = <(Position, Position, EntityInstance?)>[];
        for (final (armPos, armEnt) in arms) {
          Position? postPos;
          for (final pp in posts) {
            if ((armPos.x - pp.x).abs() + (armPos.y - pp.y).abs() == 1) {
              postPos = pp;
              break;
            }
          }
          if (postPos == null) continue;
          final sdx = armPos.x - postPos.x;
          final sdy = armPos.y - postPos.y;
          final sndx = cwFlag ? -sdy : sdy;
          final sndy = cwFlag ? sdx : -sdx;
          final newArm = Position(postPos.x + sndx, postPos.y + sndy);
          if (!state.board.isInBounds(newArm)) return null;
          if (newArm == anchorPos || newArm == newTip) {
            if (rotatingContact(armEnt, newArm, armFrom: armPos, armPivot: postPos)) {
              return [];
            }
            return null;
          }
          final obsArm = newArm == pushDest && !fillsGround
              ? obsDest
              : obstacleLayer.getAt(newArm);
          if (config['rotatingArmsConsumePushables'] == true &&
              hasAnyTag(obsArm, pushableTags)) {
            moves.add((armPos, newArm, null));
            continue;
          }
          if (obsArm != null && obsArm.kind != armK) return null;
          moves.add((armPos, newArm, armEnt));
        }
        return moves;
      }

      final syncMoves = planRot(syncPostKind, syncArmKind, isCw);
      if (syncMoves == null) return [GameEvent.actionVetoed()];
      if (contactEvent != null) return [contactEvent!];
      final revMoves = planRot(revPostKind, revArmKind, !isCw);
      if (revMoves == null) return [GameEvent.actionVetoed()];

      if (contactEvent != null) return [contactEvent!];
      final moves = [...syncMoves, ...revMoves];
      final sources = {for (final (oldP, _, _) in moves) oldP};
      final destinations = {for (final (_, newP, _) in moves) newP};
      if (sources.length != moves.length || destinations.length != moves.length) {
        return [GameEvent.actionVetoed()];
      }
      for (final (_, newP, ent) in moves) {
        if (ent != null && obstacleLayer.getAt(newP) != null &&
            !sources.contains(newP)) {
          return [GameEvent.actionVetoed()];
        }
      }

      if (pushDest != null) {
        obstacleLayer.setAt(newTip, null);
        if (fillsGround) {
          groundLayer!.setAt(pushDest, EntityInstance(fillResultKind));
        } else {
          obstacleLayer.setAt(pushDest, obsDest);
        }
      }
      for (final (oldP, _, _) in moves) {
        obstacleLayer.setAt(oldP, null);
      }
      for (final (_, newP, ent) in moves) {
        obstacleLayer.setAt(newP, ent);
        if (ent == null) {
          events.add(GameEvent('rotating_arm_crate_impact', {'position': newP}));
        }
      }
    }

    actorLayer.setAt(tipPos, null);
    actorLayer.setAt(newTip, tipEnt);
    return events;
  }
}
