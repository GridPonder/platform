import 'package:gridponder_engine/engine.dart';

/// Grounded locomotion must not inherit the generic downward-drop animation.
/// Physical objects keep their existing gravity unless the kind opts out.
bool isFallingMove(EntityKindDef? kind, Position from, Position to) =>
    // Mostly down is a fall: a sloped cell can step a falling piece sideways
    // on the way, and the drop is still drawn along the from/to line.
    to.y > from.y &&
    (to.x - from.x).abs() <= to.y - from.y &&
    kind?.motion['fallOnDown'] != false;

/// One group shares a travel clock. Honour its slowest requested per-cell
/// duration, so a fast first mover cannot truncate another mover's gait.
int groupMoveDuration(Iterable<AnimationStep> moves) => moves
    .map((move) => move.durationMs > 0 ? move.durationMs.clamp(40, 400) : 130)
    .fold<int>(
      0,
      (longest, duration) => duration > longest ? duration : longest,
    );

/// One entity travelling between two cells during a turn.
class TravellingEntity {
  final Position from;
  final Position to;
  final String layer;

  /// What the piece looks like *while it travels*, which is not always what it
  /// becomes on arrival — a boulder that shatters on impact is drawn as a
  /// boulder for the whole flight.
  final EntityInstance entity;

  /// True when the mover leaves the board on arrival (an `entity_path` that
  /// exits it). The finished board then holds nothing of it at [to].
  final bool removedAtEnd;

  const TravellingEntity({
    required this.from,
    required this.to,
    required this.layer,
    required this.entity,
    this.removedAtEnd = false,
  });
}

/// Independent moves in the first motion stage may join the avatar step.
/// A shared endpoint can link two legs of one move or hand a cell to a
/// different entity. Keep such moves in the normal staged playback.
List<AnimationStep> avatarConcurrentMoves(
  List<AnimationStep> staged,
  Map<AnimationStep, TravellingEntity> travellers,
  GameDefinition game, {
  bool actorsWithAvatar = false,
}) {
  if (staged.isEmpty) return const [];
  final firstStage = staged.first.stage;
  final bodyLayers = {
    for (final system in game.systems)
      if (system.enabled && system.type == 'trailing_body')
        (system.config['bodyLayer'] as String?) ?? 'tail',
  };
  bool sharesCell(TravellingEntity mover, TravellingEntity other) =>
      !identical(mover, other) &&
      mover.layer == other.layer &&
      (mover.from == other.from ||
          mover.from == other.to ||
          mover.to == other.from ||
          mover.to == other.to);

  return [
    for (final step in staged)
      if (step.type == 'entity_move')
        if (travellers[step] case final mover?)
          if (bodyLayers.contains(mover.layer) ||
              (actorsWithAvatar && mover.layer == 'actors') ||
              (step.stage == firstStage &&
                  (game
                              .entityKinds[step.entityKind]
                              ?.display?['moveWithAvatar'] ==
                          true) &&
                  !travellers.values.any((other) => sharesCell(mover, other))))
            step,
  ];
}

LevelState boardDuringMotion(
  LevelState postState, {
  Iterable<TravellingEntity> pending = const [],
  Iterable<TravellingEntity> inFlight = const [],
  List<GameEvent> hiddenTransforms = const [],
}) {
  final state = postState.copy();

  for (final event in hiddenTransforms.reversed) {
    final layer = event.payload['layer'] as String?;
    final fromKind = event.payload['fromKind'] as String?;
    final toKind = event.payload['toKind'] as String?;
    final pos = event.position;
    if (layer == null || fromKind == null || pos == null) continue;
    final current = state.board.getEntity(layer, pos);
    // Only undo a transform the board still shows; a cell something else
    // rewrote since is left as it stands.
    if (current == null || current.kind != toKind) continue;
    state.board.setEntity(layer, pos, EntityInstance(fromKind, current.params));
  }

  // Clear every destination first, then place: one mover's destination is
  // routinely another's origin, and doing it in two passes keeps that from
  // depending on iteration order. A mover that left the board on arrival has
  // no destination to clear.
  for (final m in pending) {
    if (m.from == m.to || m.removedAtEnd) continue;
    state.board.setEntity(m.layer, m.to, null);
  }
  // An in-flight mover is cleared even when its path ends where it began.
  for (final m in inFlight) {
    if (m.removedAtEnd) continue;
    state.board.setEntity(m.layer, m.to, null);
  }
  for (final m in pending) {
    if (m.from == m.to) continue;
    // A cell that something else already occupies is left alone — the mover
    // reappears when it lands rather than overwriting whatever is standing
    // there now.
    if (state.board.getEntity(m.layer, m.from) != null) continue;
    state.board.setEntity(m.layer, m.from, m.entity);
  }
  return state;
}

/// The `cell_transformed` events resolved after the turn's first path started,
/// in the order they happened.
///
/// A path mover passes cells whose state the turn may change behind it — a
/// signal that switches once a flow has gone through. Those changes must stay
/// hidden until the paths have landed, or the flow is seen running through the
/// signal's later state. Everything the turn resolved before the paths is
/// already on screen and stays there.
List<GameEvent> transformsAfterFirstPath(Iterable<GameEvent> events) {
  final after = <GameEvent>[];
  var pathStarted = false;
  for (final event in events) {
    if (event.type == 'entity_path_moved') {
      pathStarted = true;
    } else if (pathStarted && event.type == 'cell_transformed') {
      after.add(event);
    }
  }
  return after;
}
