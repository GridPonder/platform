import 'dart:math';
import 'package:flutter/foundation.dart' show ValueListenable, listEquals;
import 'package:flutter/material.dart';
import 'package:gridponder_engine/engine.dart';
import '../animation/actor_facing.dart';
import '../animation/cascade_playback.dart';
import '../services/pack_service.dart';
import 'catalog_panel.dart' show CatalogIcon;

part 'support_switch_overlay.dart';

/// Resolves a colour name (e.g. "red") to a Color. Pack themes can override
/// or extend the built-in palette via theme.json's `palette` block; any name
/// the pack doesn't declare falls back to the canonical defaults below. The
/// defaults are chosen to be clearly distinguishable from each other and
/// from black (void), and to work on a light background.
Color cellNamedColor(String name, {Map<String, String>? palette}) {
  final hex = palette?[name];
  if (hex != null) {
    final parsed = _parsePaletteHex(hex);
    if (parsed != null) return parsed;
  }
  return switch (name) {
    'red' => const Color(0xFFE53935),
    'blue' => const Color(0xFF1E88E5),
    'green' => const Color(0xFF43A047),
    'yellow' => const Color(0xFFFFD600),
    'orange' => const Color(0xFFFB8C00),
    'purple' => const Color(0xFF8E24AA),
    'lime' => const Color(0xFF7CB342),
    'teal' => const Color(0xFF00897B),
    'pink' => const Color(0xFFE91E63),
    _ => const Color(0xFF9E9E9E),
  };
}

Color? _parsePaletteHex(String? hex) {
  if (hex == null) return null;
  var s = hex.trim();
  if (s.startsWith('#')) s = s.substring(1);
  if (s.length == 6) s = 'FF$s';
  if (s.length != 8) return null;
  final v = int.tryParse(s, radix: 16);
  return v == null ? null : Color(v);
}

Color _themeEffectColor(
  ThemeDef? theme,
  String paletteKey,
  Color fallback, {
  bool usePrimaryFallback = false,
}) {
  final paletteColor = _parsePaletteHex(theme?.palette[paletteKey] ?? '');
  if (paletteColor != null) return paletteColor;
  if (usePrimaryFallback) {
    final primaryColor = _parsePaletteHex(theme?.primaryColor ?? '');
    if (primaryColor != null) return primaryColor;
  }
  return fallback;
}

/// Resolves a literal display-map key or stringifies an entity parameter.
/// Shared by colour, connection, and size mappings so numeric authored
/// parameters behave consistently across procedural display properties.
String? resolveDisplayMapKey(dynamic spec, EntityInstance entity) {
  if (spec is! String) return null;
  if (spec.startsWith('@param:')) {
    return entity.param(spec.substring(7))?.toString();
  }
  return spec;
}

/// Resolves optional outgoing-direction vectors declared by an entity's
/// display block. The display chooses a key (usually from an entity param),
/// then maps that key to integer `[dx, dy]` vectors. Vectors are normalized so
/// the painter can draw equally long in-cell emitter arms, including diagonals.
///
/// Example:
/// ```json
/// "connections": "@param:kernel",
/// "connectionMap": {"h": [[-1, 0], [1, 0]]}
/// ```
List<Offset> resolveDisplayConnectionVectors(
  Map<String, dynamic> display,
  EntityInstance entity,
) {
  final key = resolveDisplayMapKey(display['connections'], entity);
  if (key == null) return const [];

  final connectionMap = display['connectionMap'];
  if (connectionMap is! Map) return const [];
  final rawVectors = connectionMap[key];
  if (rawVectors is! List) return const [];

  final result = <Offset>[];
  for (final raw in rawVectors) {
    if (raw is! List || raw.length != 2) continue;
    final dx = raw[0];
    final dy = raw[1];
    if (dx is! num ||
        dy is! num ||
        !dx.isFinite ||
        !dy.isFinite ||
        (dx == 0 && dy == 0)) {
      continue;
    }
    final scale = max(dx.abs(), dy.abs()).toDouble();
    final vector = Offset(dx / scale, dy / scale);
    if (!result.contains(vector)) result.add(vector);
  }
  return result;
}

/// Optional board-space link declared by a procedural entity display.
/// A pack can point at a position parameter without teaching the renderer
/// any game-specific switch or wiring rules.
Position? resolveDisplayLinkTarget(
  Map<String, dynamic> display,
  EntityInstance entity,
) {
  final spec = display['linkTarget'];
  if (spec is! String || !spec.startsWith('@param:')) return null;
  final raw = entity.param(spec.substring(7));
  if (raw is List && raw.length == 2 && raw[0] is int && raw[1] is int) {
    return Position(raw[0] as int, raw[1] as int);
  }
  return null;
}

class _DisplayLink {
  final Position source;
  final Position target;
  final bool used;
  const _DisplayLink(this.source, this.target, this.used);
}

/// Resolves an optional diameter factor for procedural displays. A numeric
/// `size` applies directly; a param reference can select a value from
/// `sizeMap`, allowing packs to encode stable visual capacity without the
/// renderer knowing the meaning of that parameter.
double resolveDisplaySizeFactor(
  Map<String, dynamic> display,
  EntityInstance entity, {
  required double fallback,
}) {
  final spec = display['size'];
  dynamic raw = spec;
  if (spec is String && spec.startsWith('@param:')) {
    final key = resolveDisplayMapKey(spec, entity);
    final sizeMap = display['sizeMap'];
    raw = key != null && sizeMap is Map ? sizeMap[key] : null;
  }
  if (raw is! num || !raw.isFinite) return fallback;
  return raw.toDouble().clamp(0.2, 0.9).toDouble();
}

class LineOfSightFeedback {
  final Position source;
  final Position target;
  final String kind;

  const LineOfSightFeedback({
    required this.source,
    required this.target,
    required this.kind,
  });
}

/// One in-flight cell effect: which strip to draw, where, and which frame.
///
/// Driven by `theme.json`'s `effects` block — an engine event type mapped to a
/// sprite strip — so any pack can flash art at a cell without app changes.
class CellEffectPlayback {
  final Position position;
  final CellEffectDef def;
  final int frameIndex;
  final Position? targetPosition;
  final Object? firstValue;
  final Object? secondValue;
  final bool showLossImage;

  const CellEffectPlayback({
    required this.position,
    required this.def,
    required this.frameIndex,
    this.targetPosition,
    this.firstValue,
    this.secondValue,
    this.showLossImage = false,
  });
}

/// Short-lived number shown above the avatar after a resource change.
class FloatingNumberFeedback {
  final Position position;
  final int delta;
  final int id;

  const FloatingNumberFeedback({
    required this.position,
    required this.delta,
    required this.id,
  });
}

/// One entity in flight, positioned in *fractional* cells so travel between
/// cells can be interpolated instead of snapped from one cell to the next.
///
/// [squash] scales the sprite about its base — 1.0 is at rest, less than 1.0
/// compresses it, which is how a landing reads as an impact rather than a
/// stop. Volume is roughly preserved by widening as it flattens.
/// Where the avatar is between cells while a step is in flight, in fractional
/// cell units. `(2.5, 1.0)` is halfway from (2,1) to (3,1). [progress] runs
/// from 0 to 1 and selects the configured directional walk frame.
typedef AvatarMotion = ({double x, double y, double progress});

class MovingSprite {
  final EntityInstance entity;
  final double x;
  final double y;
  final double squash;
  final Position? pivot;

  const MovingSprite({
    required this.entity,
    required this.x,
    required this.y,
    this.squash = 1.0,
    this.pivot,
  });
}

/// One rectangular multi-cell object changing its bounds at sub-cell
/// precision. Elastic blocks use this while inflating so their leading edge
/// stays physically attached to any crate it is pushing instead of snapping
/// to its final footprint after the crate animation.
class MovingMultiCellObject {
  final MultiCellObjectInstance object;
  final double left;
  final double top;
  final double width;
  final double height;
  final bool selected;

  const MovingMultiCellObject({
    required this.object,
    required this.left,
    required this.top,
    required this.width,
    required this.height,
    this.selected = false,
  });
}

/// Distance a pushed object has travelled once the elastic face has advanced
/// [blockTravel] cells. A shorter object journey means the block crossed empty
/// space before making contact, so the object waits for that part of the
/// animation instead of appearing to move by itself.
double elasticPushObjectTravel({
  required double blockTravel,
  required double totalBlockDistance,
  required double objectDistance,
}) => (blockTravel - (totalBlockDistance - objectDistance)).clamp(
  0.0,
  objectDistance,
);

/// Fractional rectangle occupied by an elastic block while its leading edge
/// grows [travelled] cells in [direction].
Rect elasticBlockRect(Rect start, String direction, double travelled) {
  return switch (direction) {
    'left' => Rect.fromLTRB(
      start.left - travelled,
      start.top,
      start.right,
      start.bottom,
    ),
    'right' => Rect.fromLTRB(
      start.left,
      start.top,
      start.right + travelled,
      start.bottom,
    ),
    'up' => Rect.fromLTRB(
      start.left,
      start.top - travelled,
      start.right,
      start.bottom,
    ),
    'down' => Rect.fromLTRB(
      start.left,
      start.top,
      start.right,
      start.bottom + travelled,
    ),
    _ => start,
  };
}

/// Interpolates all four edges of an elastic block. Inflation moves one edge
/// outward; collapse moves the opposite edge inward, so the same interpolation
/// covers both motions without snapping between whole-cell footprints.
Rect elasticBlockRectTween(Rect start, Rect end, double progress) {
  final t = progress.clamp(0.0, 1.0);
  double tween(double from, double to) => from + (to - from) * t;
  return Rect.fromLTRB(
    tween(start.left, end.left),
    tween(start.top, end.top),
    tween(start.right, end.right),
    tween(start.bottom, end.bottom),
  );
}

/// Resolves the sprite path for an entity instance, including optional
/// direction-aware motion sprites declared under `motion.sprites`.
String? resolveEntitySpritePath(
  EntityKindDef? kindDef,
  EntityInstance entity, {
  String? facingDirection,
}) {
  final sprite = kindDef?.sprite;
  if (sprite == null) return null;

  final motionSprite = _motionSpritePath(
    kindDef!.motion,
    entity,
    facingDirection: facingDirection,
  );
  if (motionSprite != null) return motionSprite;

  final spriteParam = kindDef.spriteParam;
  if (spriteParam == null) return sprite;
  // Every `{name}` placeholder is filled from the instance param of that
  // name, so one sprite path can vary along several params at once.
  return _fillSpriteParams(sprite, entity);
}

String _fillSpriteParams(String sprite, EntityInstance entity) =>
    sprite.replaceAllMapped(
      RegExp(r'\{(\w+)\}'),
      (m) => entity.param(m[1]!)?.toString() ?? '0',
    );

/// Finds the position of the first entity of [kind] on [layerId], or null.
Position? _findKindPosition(Board board, String layerId, String kind) {
  final layer = board.layers[layerId];
  if (layer == null) return null;
  for (final entry in layer.entries()) {
    if (entry.value.kind == kind) return entry.key;
  }
  return null;
}

/// Reconstructs, for each of [headKinds], the ordered sequence of distinct
/// positions that entity kind has occupied across [statesChronological]
/// (oldest first, [state] itself last). This is what tells a *connected*
/// body sprite apart from a merely-adjacent one: two trail cells only count
/// as connected when they are consecutive in the actor's actual travel path,
/// not just neighbors on the grid — a path can legally coil back within one
/// cell of itself without the two strands being the same connection.
Map<String, List<Position>> computeHeadPaths(
  GameDefinition game,
  List<LevelState> statesChronological,
  Set<String> headKinds,
) {
  final result = <String, List<Position>>{};
  for (final headKind in headKinds) {
    final layerId = game.entityKinds[headKind]?.layer;
    if (layerId == null) continue;
    final path = <Position>[];
    Position? prev;
    for (final st in statesChronological) {
      final pos = _findKindPosition(st.board, layerId, headKind);
      if (pos == null) continue;
      if (prev == null || pos != prev) {
        path.add(pos);
        prev = pos;
      }
    }
    result[headKind] = path;
  }
  return result;
}

/// Direction from [from] to [to] when the two share a row or column —
/// adjacent (the common case) or many cells apart, which happens when a
/// system like `terrain_skip` relocates an actor several cells in one
/// straight hop. Returns null when they aren't colinear (or are the same
/// cell), since no single connector direction describes that.
String? _dirName(Position from, Position to) {
  final dx = to.x - from.x;
  final dy = to.y - from.y;
  if (dx == 0 && dy == 0) return null;
  if (dy == 0) return dx > 0 ? 'right' : 'left';
  if (dx == 0) return dy > 0 ? 'down' : 'up';
  return null;
}

/// Maps the set of directions a body cell connects to onto a sprite-name
/// suffix. Two opposite directions are a straight run; two adjacent
/// directions are a corner named by the pair (`corner_tl` = connects up and
/// left, i.e. a "top → left" turn); one direction (a path endpoint) reuses
/// the straight sprite for whichever axis it lies on.
String? _connectedBodySuffix(Set<String> dirs) {
  if (dirs.length == 2) {
    if (dirs.containsAll(const ['left', 'right'])) return 'h';
    if (dirs.containsAll(const ['up', 'down'])) return 'v';
    if (dirs.containsAll(const ['up', 'left'])) return 'corner_tl';
    if (dirs.containsAll(const ['up', 'right'])) return 'corner_tr';
    if (dirs.containsAll(const ['down', 'left'])) return 'corner_bl';
    if (dirs.containsAll(const ['down', 'right'])) return 'corner_br';
    return null;
  }
  if (dirs.length == 1) {
    final d = dirs.first;
    return (d == 'left' || d == 'right') ? 'h' : 'v';
  }
  return null;
}

/// Resolves a connected-body sprite for the entity at [pos] when [kindDef]
/// declares a `connectedBody` block in its `display` data:
/// `{"headKind": "snake_red", "spriteBase": "assets/sprites/body_connected/body_red"}`.
/// Looks at which neighbors of [pos] are its actual predecessor/successor
/// along that head kind's travel path in [headPaths] (see
/// [computeHeadPaths]) and picks the straight/corner sprite that matches.
/// Returns null when the kind isn't connected-body, or when no orientation
/// can be determined — callers should fall back to the kind's normal sprite.
String? connectedBodySpritePath(
  EntityKindDef? kindDef,
  Position pos,
  Map<String, List<Position>> headPaths,
) {
  final cb = kindDef?.display?['connectedBody'];
  if (cb is! Map) return null;
  final headKind = cb['headKind'] as String?;
  final spriteBase = cb['spriteBase'] as String?;
  if (headKind == null || spriteBase == null) return null;

  final path = headPaths[headKind];
  if (path == null) return null;
  // A cell can appear more than once in the path — e.g. a `terrain_skip`
  // lets a snake re-enter a cell it passed straight through earlier,
  // without marking a trail there the first time (no `visited_*` transform
  // fires for a skip-triggering departure). The trail sprite standing there
  // now belongs to the most recent visit, so its neighbors must come from
  // that occurrence, not an earlier stale pass-through.
  final idx = path.lastIndexOf(pos);
  if (idx == -1) return null;

  final dirs = <String>{};
  if (idx > 0) {
    final dir = _dirName(pos, path[idx - 1]);
    if (dir != null) dirs.add(dir);
  }
  if (idx < path.length - 1) {
    final dir = _dirName(pos, path[idx + 1]);
    if (dir != null) dirs.add(dir);
  }

  final suffix = _connectedBodySuffix(dirs);
  if (suffix == null) return null;
  return '${spriteBase}_$suffix.png';
}

/// Resolves a connected-head sprite for the head entity at [pos] when
/// [kindDef] declares a `connectedHead` block in its `display` data:
/// `{"spriteBase": "assets/sprites/snake_red_01"}`. The head kind is looked
/// up by its own entry in [headPaths] (it's the same map [computeHeadPaths]
/// already built for the body): the entry immediately before the head's own
/// position in its path is the first body segment, and its direction picks
/// which of the four single-direction variants (`_up`/`_down`/`_left`/
/// `_right`) to show. Returns null (fall back to the kind's plain static
/// sprite) once the snake hasn't moved yet, or the trail was just cleared by
/// a portal, since there is no neighbor to connect to.
String? connectedHeadSpritePath(
  EntityKindDef? kindDef,
  EntityInstance entity,
  Position pos,
  Map<String, List<Position>> headPaths,
) {
  final ch = kindDef?.display?['connectedHead'];
  if (ch is! Map) return null;
  final spriteBase = ch['spriteBase'] as String?;
  if (spriteBase == null) return null;

  final path = headPaths[entity.kind];
  if (path == null || path.length < 2) return null;
  if (path.last != pos) return null;

  final prev = path[path.length - 2];
  final dir = _dirName(pos, prev);
  if (dir == null) return null;

  return '${spriteBase}_$dir.png';
}

({bool visible, String? path, bool mirrorHorizontally})
resolveAvatarSpriteChoice(
  AvatarThemeDef? theme,
  String direction, {
  bool moving = false,
  double progress = 0,
  String? cellState,
}) {
  if (theme?.visible == false) {
    return (visible: false, path: null, mirrorHorizontally: false);
  }

  AvatarSpriteEntry? resolve(String requestedDirection) {
    if (moving) {
      return theme?.sprites['walk']?[requestedDirection] ??
          theme?.sprites['moving']?[requestedDirection] ??
          theme?.resolve('idle', requestedDirection);
    }
    return theme?.resolve(cellState ?? 'idle', requestedDirection);
  }

  var entry = resolve(direction);
  var mirrorHorizontally = false;
  if (entry?.mirror case final mirrorDirection?) {
    entry = resolve(mirrorDirection);
    mirrorHorizontally = true;
  }
  final frames = entry?.frames;
  final normalizedProgress = progress < 0
      ? 0.0
      : (progress >= 1 ? 0.999999 : progress);
  final frameIndex = frames?.isNotEmpty == true
      ? (normalizedProgress * frames!.length).floor()
      : 0;
  final path =
      entry?.staticPath ??
      (frames?.isNotEmpty == true ? frames![frameIndex] : null);
  return (visible: true, path: path, mirrorHorizontally: mirrorHorizontally);
}

/// Layer ids in the order the pack declares them (first = bottom), per the
/// DSL spec. Cached per [GameDefinition]: this is read once per cell per
/// frame, and the layer stack never changes for a loaded game.
final Expando<List<String>> _boardLayerOrderCache = Expando<List<String>>();

List<String> resolveBoardLayerOrder(GameDefinition game) =>
    _boardLayerOrderCache[game] ??= List<String>.unmodifiable([
      for (final layer in game.layers) layer.id,
    ]);

/// Render-only attachments. Their board cells and engine rules stay intact.
List<EntityInstance> avatarAttachedEntities(
  LevelState state,
  GameDefinition game,
) {
  final position = state.avatar.position;
  if (!state.avatar.enabled || position == null) return const [];
  return [
    for (final layer in state.board.layers.keys)
      if (state.board.getEntity(layer, position) case final entity?)
        if (game.entityKinds[entity.kind]?.display?['followAvatar'] == true)
          entity,
  ];
}

String? _motionSpritePath(
  Map<String, dynamic> motion,
  EntityInstance entity, {
  String? facingDirection,
}) {
  final sprites = motion['sprites'];
  if (sprites is! Map) return null;

  final movementDirection = entity.param('_motionDirection');
  if (movementDirection is String) {
    final walk = sprites['walk'];
    final frames = walk is Map ? walk[movementDirection] : null;
    if (frames is List && frames.isNotEmpty) {
      final rawFrame = entity.param('_motionFrame');
      final frame = rawFrame is int ? rawFrame : 0;
      return frames[frame % frames.length] as String?;
    }
  }

  if (facingDirection != null) {
    final idle = sprites['idle'];
    final frame = idle is Map ? idle[facingDirection] : null;
    if (frame is String) return frame;
  }

  return null;
}

int resolveEntityMotionFrame(
  EntityKindDef? kindDef,
  double elapsedMs,
  double travelled,
) {
  final raw = kindDef?.motion['frameDurationMs'];
  if (raw is num && raw > 0) {
    return (elapsedMs / raw.toDouble()).floor();
  }
  return travelled.floor();
}

class _ColumnGuidePainter extends CustomPainter {
  final double cellSize;
  final int rows;
  final int columns;
  final Color background;
  final Color? line;

  const _ColumnGuidePainter({
    required this.cellSize,
    required this.rows,
    required this.columns,
    required this.background,
    required this.line,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final bounds = Offset.zero & size;
    final wash = LinearGradient(
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
      colors: [
        Color.lerp(background, Colors.white, 0.048)!,
        background,
        Color.lerp(background, Colors.black, 0.24)!,
      ],
    );
    canvas.drawRect(bounds, Paint()..shader = wash.createShader(bounds));
    final ink = line;
    if (ink == null) return;

    final guide = Paint()..strokeWidth = 0.75;
    guide.color = ink.withValues(alpha: ink.a * 0.35);
    for (var y = 1; y < rows; y++) {
      final top = y * cellSize;
      canvas.drawLine(Offset(0, top), Offset(size.width, top), guide);
    }
    guide.color = ink;
    for (var x = 1; x < columns; x++) {
      final left = x * cellSize;
      canvas.drawLine(Offset(left, 0), Offset(left, size.height), guide);
    }
  }

  @override
  bool shouldRepaint(covariant _ColumnGuidePainter oldDelegate) =>
      cellSize != oldDelegate.cellSize ||
      rows != oldDelegate.rows ||
      columns != oldDelegate.columns ||
      background != oldDelegate.background ||
      line != oldDelegate.line;
}

class BoardRenderer extends StatelessWidget {
  final LevelState state;
  final GameDefinition game;
  final PackService packService;

  /// Optional overlay sprites rendered on top of the objects layer, used during
  /// entity destruction animations. Maps cell position → DSL sprite path.
  /// Resolved pack-first then gridponder-base, matching static sprite behaviour.
  final Map<Position, String>? animationOverlays;

  /// Called when the user taps/clicks a cell. Enables tap-to-act gestures.
  final void Function(int x, int y)? onCellTap;

  /// Called with the cell the pointer entered, or `(null, null)` when it
  /// leaves the board. Only wired up where a pointer exists.
  final void Function(int? x, int? y)? onCellHover;

  /// What each action available to the player would set in motion, keyed by
  /// the cell that action targets: the cells that would move if it were taken,
  /// in the positions they occupy now. An entry mapped to an empty set is an
  /// action that is legal but moves nothing.
  ///
  /// Drawn as a marker on each target plus, for the target under the pointer,
  /// an outline around what it would release — so a destructive verb can be
  /// read before it is committed rather than inferred after.
  final Map<Position, Set<Position>> actionPreviews;

  /// Which entry of [actionPreviews] the pointer is over. When null, a single
  /// target that would actually move something is outlined on its own, so the
  /// common case needs no pointer at all.
  final Position? hoveredPreviewTarget;

  /// Entities currently in flight, drawn above the board at fractional cell
  /// positions. A listenable rather than a plain list so motion can be driven
  /// at frame rate without rebuilding the board underneath it.
  final ValueListenable<List<MovingSprite>>? movingSprites;

  /// Accepted-move history, oldest first, *not* including [state] itself —
  /// pass the owning `TurnEngine`'s `history`. Used to reconstruct each
  /// `connectedBody` actor's actual travel path so trail sprites (e.g. the
  /// snake's body) connect to their real neighbors in the path rather than
  /// merely adjacent cells. Omit it (or leave empty) for packs that don't use
  /// `connectedBody` — the board renders exactly as before.
  final List<LevelState> history;

  /// Rectangular multi-cell objects whose bounds are changing between cells.
  /// Kept separate from [movingSprites] because these stretch rather than
  /// translate as a one-cell sprite.
  final ValueListenable<List<MovingMultiCellObject>>? movingMultiCellObjects;

  /// Last known facing per actor cell, see [actorIdleFacing]. Used to render
  /// idle actor sprites after movement animation has finished.
  final Map<Position, String> actorFacingAt;
  final Map<String, Map<Position, String>> otherFacingAt;

  /// When set, cell_flooded entities are rendered in this color instead of
  /// their default color — used by Flood Colors to show the last chosen color.
  final Color? floodedColorOverride;

  /// When set, the avatar is rendered at this position instead of
  /// state.avatar.position — used during ice slide animations.
  final Position? avatarPositionOverride;

  /// The avatar's position mid-step, driven at frame rate. A listenable rather
  /// than a plain value so a step repaints the avatar alone instead of
  /// rebuilding every cell under it — the same reason [movingSprites] is one.
  final ValueListenable<AvatarMotion?>? avatarMotion;

  /// Hold the previous turn's attachments until motion has finished.
  final List<EntityInstance>? avatarAttachmentsOverride;

  /// UI-only selection state for direct-manipulation multi-cell objects.
  final String? selectedMultiCellObjectId;

  /// UI-only selection state for an individually controlled actor.
  final Position? selectedActorPosition;

  /// UI-only selection state for a directly manipulated board cell.
  final Position? selectedCellPosition;

  /// Short-lived visual feedback for a line-of-sight detection event.
  final List<LineOfSightFeedback> lineOfSightFeedbacks;

  /// Short-lived sprite-strip effects playing at specific cells, declared by
  /// the pack theme's `effects` block (e.g. a burst wherever a capture flipped
  /// a cell).
  ///
  /// A listenable for the same reason [movingSprites] is one: a single turn can
  /// light dozens of cells, and advancing their frames should repaint the
  /// bursts rather than every cell of the board underneath them.
  final ValueListenable<List<CellEffectPlayback>>? cellEffects;
  final ValueListenable<List<FloatingNumberFeedback>>? floatingNumbers;

  /// Short-lived numeric feedback while a cascade event stream is replayed.
  /// The board state underneath already contains the value for this phase;
  /// this overlay makes the cause of that change visible to the player.
  final Map<Position, CascadeCellFeedback> cascadeFeedbacks;

  /// Energy pulses travelling from exploding cells to receiving nodes during
  /// the incoming-charge phase of cascade playback.
  final List<CascadeTransferFeedback> cascadeTransfers;

  const BoardRenderer({
    super.key,
    required this.state,
    required this.game,
    required this.packService,
    this.animationOverlays,
    this.onCellTap,
    this.actorFacingAt = const {},
    this.otherFacingAt = const {},
    this.floodedColorOverride,
    this.avatarPositionOverride,
    this.avatarMotion,
    this.avatarAttachmentsOverride,
    this.selectedMultiCellObjectId,
    this.selectedActorPosition,
    this.selectedCellPosition,
    this.lineOfSightFeedbacks = const [],
    this.cellEffects,
    this.cascadeFeedbacks = const {},
    this.cascadeTransfers = const [],
    this.floatingNumbers,
    this.onCellHover,
    this.actionPreviews = const {},
    this.hoveredPreviewTarget,
    this.movingSprites,
    this.history = const [],
    this.movingMultiCellObjects,
  });

  /// Per-headKind ordered travel path for every `connectedBody` kind the pack
  /// declares (see [connectedBodySpritePath]). Cheap to recompute per build:
  /// only scanned when at least one entity kind opts in, and history for this
  /// genre of puzzle is at most a few hundred moves over a small board.
  Map<String, List<Position>> _connectedBodyPaths() {
    final headKinds = <String>{};
    for (final kindDef in game.entityKinds.values) {
      final cb = kindDef.display?['connectedBody'];
      if (cb is Map && cb['headKind'] is String) {
        headKinds.add(cb['headKind'] as String);
      }
      // A `connectedHead` kind is its own headKind: it needs its own path
      // (predecessor/successor of *its own* position) to know which single
      // direction its neck should point in.
      if (kindDef.display?['connectedHead'] is Map) {
        headKinds.add(kindDef.id);
      }
    }
    if (headKinds.isEmpty) return const {};
    return computeHeadPaths(game, [...history, state], headKinds);
  }

  /// Wraps a cell so pointer movement over it can drive the action preview.
  /// A no-op wherever nothing is listening — touch input included.
  Widget _hoverable(int x, int y, Widget child) {
    if (onCellHover == null) return child;
    return MouseRegion(
      onEnter: (_) => onCellHover!(x, y),
      onExit: (_) => onCellHover!(null, null),
      child: child,
    );
  }

  /// Draws one in-flight entity at its current sub-cell position. Reuses the
  /// cell renderer so sprite-backed and procedurally-drawn entities travel the
  /// same way, and squashes about the base so a landing lands.
  Widget _buildMovingSprite(MovingSprite sprite, double cellSize) {
    final tile = _Cell(
      x: 0,
      y: 0,
      state: state,
      game: game,
      packService: packService,
      cellSize: cellSize,
      entityOverride: sprite.entity,
      actorFacingAt: actorFacingAt,
      otherFacingAt: otherFacingAt,
      floodedColorOverride: floodedColorOverride,
    );
    return Positioned(
      left: sprite.x * cellSize,
      top: sprite.y * cellSize,
      width: cellSize,
      height: cellSize,
      child: sprite.squash == 1.0
          ? tile
          : Transform(
              alignment: Alignment.bottomCenter,
              transform: Matrix4.diagonal3Values(
                2 - sprite.squash,
                sprite.squash,
                1,
              ),
              child: tile,
            ),
    );
  }

  Widget _buildMovingPivotLink(MovingSprite sprite, double cellSize) {
    final pivot = sprite.pivot!;
    final dx = sprite.x - pivot.x;
    final dy = sprite.y - pivot.y;
    final width = (sqrt(dx * dx + dy * dy) - .4) * cellSize;
    final height = cellSize * .15;
    return Positioned(
      left: (pivot.x + .5 + dx / 2) * cellSize - width / 2,
      top: (pivot.y + .5 + dy / 2) * cellSize - height / 2,
      width: width,
      height: height,
      child: Transform.rotate(
        angle: atan2(dy, dx),
        child: DecoratedBox(
          decoration: BoxDecoration(
            gradient: const LinearGradient(
              begin: Alignment.topCenter,
              end: Alignment.bottomCenter,
              colors: [Color(0xFFCBD5E1), Color(0xFF64748B), Color(0xFF334155)],
            ),
            border: Border.all(color: const Color(0xFF0F172A)),
          ),
        ),
      ),
    );
  }

  Widget _buildMovingMultiCellObject(
    MovingMultiCellObject motion,
    double cellSize,
  ) {
    final background =
        _mcoDisplay(motion.object, cellSize) ??
        ColoredBox(
          color: cellNamedColor('grey', palette: packService.theme?.palette),
        );
    final borderWidth = (cellSize * 0.055).clamp(2.0, 4.0);
    return Positioned(
      left: motion.left * cellSize,
      top: motion.top * cellSize,
      width: motion.width * cellSize,
      height: motion.height * cellSize,
      child: Stack(
        fit: StackFit.expand,
        children: [
          background,
          if (motion.selected)
            DecoratedBox(
              decoration: BoxDecoration(
                border: Border.all(
                  color: const Color(0xFFFFC107),
                  width: borderWidth,
                ),
              ),
            ),
        ],
      ),
    );
  }

  Widget _tappable(int x, int y, Widget child) {
    if (onCellTap == null) return child;
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: () => onCellTap!(x, y),
      child: child,
    );
  }

  /// The cell size [build] uses for a board of [cols] x [rows] laid out in
  /// [constraints]. Exposed so a parent that transforms the board (the play
  /// screen's zoom camera) can locate cells without re-deriving the rule.
  static double cellSizeFor(
    BoxConstraints constraints,
    int cols,
    int rows, {
    double maxCellSize = 70,
  }) {
    return (constraints.maxWidth / cols)
        .clamp(15.0, max(15.0, maxCellSize))
        .clamp(0.0, constraints.maxHeight / rows)
        .toDouble();
  }

  @override
  Widget build(BuildContext context) {
    final board = state.board;
    final cols = board.width;
    final rows = board.height;
    final bodyPaths = _connectedBodyPaths();
    final theme = packService.theme;
    final style = theme?.boardStyle;
    final columnGuides = style?.columnGuides == true;
    final switches = _SupportSwitches.fromBoard(state.board, game);

    return LayoutBuilder(
      builder: (context, constraints) {
        final cellSize = cellSizeFor(
          constraints,
          cols,
          rows,
          maxCellSize:
              (packService.presentation?['maxCellSize'] as num?)?.toDouble() ??
              70,
        );

        final gridWidth = cellSize * cols;
        final gridHeight = cellSize * rows;

        // Background structures such as pipes stay below cell layers. Physical
        // sliding blocks render above them so covered objects remain hidden.
        final backgroundMcos = state.board.multiCellObjects
            .where((mco) => !game.hasTag(mco.kind, 'sliding_block'))
            .toList();
        final foregroundMcos = state.board.multiCellObjects
            .where((mco) => game.hasTag(mco.kind, 'sliding_block'))
            .toList();

        // Background structures replace the ground tile (for example pipes).
        // Foreground multi-cell objects keep the ground below them so
        // transparent sprites render correctly.
        final backgroundMcoPosSet = <Position>{
          for (final mco in backgroundMcos) ...mco.cells,
        };
        final displayLinks = <_DisplayLink>[];
        for (final layer in board.layers.values) {
          for (final entry in layer.entries()) {
            final display = game.entityKinds[entry.value.kind]?.display;
            if (display == null) continue;
            final target = resolveDisplayLinkTarget(display, entry.value);
            if (target == null || !board.isInBounds(target)) continue;
            final usedSpec = display['linkUsed'];
            final used = usedSpec is String && usedSpec.startsWith('@param:')
                ? entry.value.param(usedSpec.substring(7)) == true
                : false;
            displayLinks.add(_DisplayLink(entry.key, target, used));
          }
        }

        final contents = SizedBox(
          width: gridWidth,
          height: gridHeight,
          child: Stack(
            children: [
              if (columnGuides)
                Positioned.fill(
                  child: RepaintBoundary(
                    child: CustomPaint(
                      painter: _ColumnGuidePainter(
                        cellSize: cellSize,
                        rows: rows,
                        columns: cols,
                        background: cellNamedColor(
                          'board',
                          palette: theme?.palette,
                        ),
                        line: style!.showGridLines
                            ? _parsePaletteHex(style.gridLineColor)
                            : null,
                      ),
                    ),
                  ),
                ),
              for (final mco in backgroundMcos)
                ..._buildMcoCells(
                  mco,
                  cellSize,
                  selected: mco.id == selectedMultiCellObjectId,
                ),
              for (int y = 0; y < rows; y++)
                for (int x = 0; x < cols; x++)
                  Positioned(
                    left: x * cellSize,
                    top: y * cellSize,
                    width: cellSize,
                    height: cellSize,
                    child: _hoverable(
                      x,
                      y,
                      _tappable(
                        x,
                        y,
                        _Cell(
                          x: x,
                          y: y,
                          state: state,
                          game: game,
                          packService: packService,
                          cellSize: cellSize,
                          skipGround: backgroundMcoPosSet.contains(
                            Position(x, y),
                          ),
                          actorFacingAt: actorFacingAt,
                          otherFacingAt: otherFacingAt,
                          floodedColorOverride: floodedColorOverride,
                          bodyPaths: bodyPaths,
                          switchPlateLayer:
                              switches.plates[Position(x, y)]?.layer,
                        ),
                      ),
                    ),
                  ),
              if (displayLinks.isNotEmpty)
                Positioned.fill(
                  child: IgnorePointer(
                    child: CustomPaint(
                      painter: _DisplayLinkPainter(
                        displayLinks,
                        cellSize,
                        _themeEffectColor(
                          packService.theme,
                          'cascade_switch_link',
                          const Color(0xFF5F8DCE),
                        ),
                      ),
                    ),
                  ),
                ),
              for (final mco in foregroundMcos)
                ..._buildMcoCells(
                  mco,
                  cellSize,
                  selected: mco.id == selectedMultiCellObjectId,
                ),
              // Region outlines: stroke the perimeter of contiguous cells
              // for any kind that has `outline` set in game.json. Painted
              // above cells but below avatar / animation overlays so the
              // border is always visible on top of the fill.
              Positioned.fill(
                child: IgnorePointer(
                  child: CustomPaint(
                    painter: _OutlinePainter(state, game, cellSize),
                  ),
                ),
              ),
              if (game.systems.any((s) => s.enabled && s.type == 'rigid_pivot'))
                Positioned.fill(
                  child: IgnorePointer(
                    child: CustomPaint(
                      painter: _RigidPivotPainter(state, game, cellSize),
                    ),
                  ),
                ),
              if (movingMultiCellObjects case final objects?)
                Positioned.fill(
                  child: IgnorePointer(
                    child: ValueListenableBuilder<List<MovingMultiCellObject>>(
                      valueListenable: objects,
                      builder: (context, inFlight, _) => Stack(
                        children: [
                          for (final object in inFlight)
                            _buildMovingMultiCellObject(object, cellSize),
                        ],
                      ),
                    ),
                  ),
                ),
              // Entities in flight. Rebuilt on their own listenable so a fall
              // can be driven at frame rate without rebuilding every cell
              // underneath it.
              if (movingSprites case final sprites?)
                Positioned.fill(
                  child: IgnorePointer(
                    child: ValueListenableBuilder<List<MovingSprite>>(
                      valueListenable: sprites,
                      builder: (context, inFlight, _) => Stack(
                        children: [
                          for (final s in inFlight)
                            if (s.pivot != null)
                              _buildMovingPivotLink(s, cellSize),
                          for (final s in inFlight)
                            _buildMovingSprite(s, cellSize),
                        ],
                      ),
                    ),
                  ),
                ),
              if (switches.plates.isNotEmpty)
                Positioned.fill(
                  child: IgnorePointer(
                    child: _SupportSwitchOverlay(
                      switches: switches,
                      cellSize: cellSize,
                      actionCount: state.actionCount,
                      packService: packService,
                    ),
                  ),
                ),
              // What the player's available actions would do, drawn above the
              // board but below the avatar so it never hides who is standing
              // where.
              if (actionPreviews.isNotEmpty)
                Positioned.fill(
                  child: IgnorePointer(
                    child: CustomPaint(
                      painter: _ActionPreviewPainter(
                        actionPreviews,
                        hoveredPreviewTarget,
                        cellSize,
                      ),
                    ),
                  ),
                ),
              if (selectedActorPosition case final selectedPos?)
                _buildSelectionRing(selectedPos, cellSize, 'selected-actor'),
              if (animationOverlays != null)
                for (final entry in animationOverlays!.entries)
                  _buildAnimOverlay(entry.key, entry.value, cellSize),
              if (selectedCellPosition case final selectedPos?)
                _buildSelectionRing(selectedPos, cellSize, 'selected-cell'),
              if (cascadeTransfers.isNotEmpty)
                Positioned.fill(
                  child: IgnorePointer(
                    child: TweenAnimationBuilder<double>(
                      key: ValueKey(
                        'cascade-transfers-${cascadeTransfers.first.pulseId}',
                      ),
                      tween: Tween(begin: 0, end: 1),
                      duration: cascadePulseDuration,
                      builder: (context, progress, _) => CustomPaint(
                        painter: _CascadeTransferPainter(
                          cascadeTransfers,
                          cellSize,
                          progress,
                          _themeEffectColor(
                            packService.theme,
                            'cascade_transfer',
                            const Color(0xFF78A7E8),
                            usePrimaryFallback: true,
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              for (final entry in cascadeFeedbacks.entries)
                _buildCascadeFeedback(entry.key, entry.value, cellSize),
              if (state.overlay != null)
                _buildOverlay(state.overlay!, cellSize),
              if (lineOfSightFeedbacks.isNotEmpty)
                Positioned.fill(
                  child: IgnorePointer(
                    child: CustomPaint(
                      painter: _LineOfSightFeedbackPainter(
                        lineOfSightFeedbacks,
                        cellSize,
                        packService.theme?.avatar?.sightPulse ?? false,
                      ),
                    ),
                  ),
                ),
              for (final feedback in lineOfSightFeedbacks)
                if (feedback.kind != 'avatar' ||
                    packService.theme?.avatar?.sightPulse != true)
                  _buildLineOfSightTargetFeedback(feedback, cellSize),
              if (cellEffects case final effects?)
                Positioned.fill(
                  child: IgnorePointer(
                    child: ValueListenableBuilder<List<CellEffectPlayback>>(
                      valueListenable: effects,
                      builder: (context, playing, _) => Stack(
                        children: [
                          for (final effect in playing)
                            _buildCellEffect(effect, cellSize),
                        ],
                      ),
                    ),
                  ),
                ),
              if (state.avatar.enabled && state.avatar.position != null)
                if (avatarMotion case final motion?)
                  ValueListenableBuilder<AvatarMotion?>(
                    valueListenable: motion,
                    builder: (context, inFlight, _) =>
                        _buildAvatarLayer(cellSize, inFlight),
                  )
                else
                  _buildAvatarLayer(cellSize, null),
              if (floatingNumbers case final numbers?)
                Positioned.fill(
                  child: IgnorePointer(
                    child: ValueListenableBuilder<List<FloatingNumberFeedback>>(
                      valueListenable: numbers,
                      builder: (context, feedbacks, _) => Stack(
                        clipBehavior: Clip.none,
                        children: [
                          for (final feedback in feedbacks)
                            _buildFloatingNumber(feedback, cellSize),
                        ],
                      ),
                    ),
                  ),
                ),
            ],
          ),
        );
        if (!columnGuides) return contents;
        final radius = BorderRadius.circular((cellSize * 0.18).clamp(0.0, 9.0));
        return DecoratedBox(
          decoration: BoxDecoration(
            borderRadius: radius,
            boxShadow: const [
              BoxShadow(color: Color(0xFF334650), spreadRadius: 1),
              BoxShadow(
                color: Colors.black26,
                blurRadius: 8,
                offset: Offset(0, 4),
              ),
            ],
          ),
          child: ClipRRect(borderRadius: radius, child: contents),
        );
      },
    );
  }

  List<Widget> _buildMcoCells(
    MultiCellObjectInstance mco,
    double cellSize, {
    bool selected = false,
  }) {
    final exitList = mco.params['exitPosition'] as List?;
    final exitPos = exitList != null
        ? Position(exitList[0] as int, exitList[1] as int)
        : null;
    final queue =
        (mco.params['queue'] as List?)?.map((e) => e as int).toList() ?? [];
    final currentIndex = (mco.params['currentIndex'] as int?) ?? 0;

    // Assign queued values to pipe cells.
    final bodyValues = <Position, int>{};
    final pipeSlots = mco.params['pipeSlots'] as List?;
    if (pipeSlots != null) {
      // Bidirectional (slot model): pipeSlots[i] maps directly to mco.cells[i].
      final cells = mco.cells.toList();
      for (int i = 0; i < cells.length && i < pipeSlots.length; i++) {
        final v = pipeSlots[i];
        if (v != null) bodyValues[cells[i]] = v as int;
      }
    } else {
      // Unidirectional (counter model): exit cell gets next-to-drop, then cells further back.
      final remaining = queue.skip(currentIndex).toList();
      if (remaining.isNotEmpty) {
        final orderedCells = mco.cells.toList()
          ..sort((a, b) {
            final da = exitPos != null
                ? (a.x - exitPos.x).abs() + (a.y - exitPos.y).abs()
                : 0;
            final db = exitPos != null
                ? (b.x - exitPos.x).abs() + (b.y - exitPos.y).abs()
                : 0;
            return da.compareTo(db);
          });
        for (int i = 0; i < orderedCells.length && i < remaining.length; i++) {
          bodyValues[orderedCells[i]] = remaining[i];
        }
      }
    }

    return mco.cells.map((pos) {
      final sprite = mco.cellSprites[pos];

      Widget background;
      if (sprite != null) {
        background = Image(
          image: packService.resolvePackImage(sprite),
          width: cellSize,
          height: cellSize,
          fit: BoxFit.cover,
          errorBuilder: (_, __, ___) =>
              _mcoFallback(pos, mco, exitPos, cellSize),
        );
      } else {
        background =
            _mcoDisplay(mco, cellSize) ??
            _mcoFallback(pos, mco, exitPos, cellSize);
      }

      // Queue value label rendered on top of the background.
      Widget? label;
      if (bodyValues.containsKey(pos)) {
        label = Center(
          child: Text(
            '${bodyValues[pos]}',
            style: TextStyle(
              color: Colors.white,
              fontSize: cellSize * 0.38,
              fontWeight: FontWeight.bold,
            ),
          ),
        );
      }

      final cell = Stack(
        fit: StackFit.expand,
        children: [
          background,
          if (label != null) label,
          if (selected)
            _selectedMcoCellOverlay(pos, mco.cells.toSet(), cellSize),
        ],
      );

      return Positioned(
        left: pos.x * cellSize,
        top: pos.y * cellSize,
        width: cellSize,
        height: cellSize,
        child: cell,
      );
    }).toList();
  }

  Widget? _mcoDisplay(MultiCellObjectInstance mco, double cellSize) {
    final display = game.entityKinds[mco.kind]?.display;
    if (display == null) return null;
    final colorSpec = display['color'];
    Color? color;
    if (colorSpec is String) {
      if (colorSpec.startsWith('@param:')) {
        final value = mco.params[colorSpec.substring(7)];
        if (value is String) {
          color = cellNamedColor(value, palette: packService.theme?.palette);
        }
      } else {
        color = cellNamedColor(colorSpec, palette: packService.theme?.palette);
      }
    }
    color ??= cellNamedColor('grey', palette: packService.theme?.palette);

    return switch (display['type']) {
      'fill' => ColoredBox(color: color),
      'tile' => Container(
        margin: EdgeInsets.all(cellSize * 0.1),
        decoration: BoxDecoration(
          color: color,
          borderRadius: BorderRadius.circular(cellSize * 0.1),
          boxShadow: const [
            BoxShadow(
              color: Colors.black26,
              blurRadius: 2,
              offset: Offset(1, 1),
            ),
          ],
        ),
      ),
      'circle' => Center(
        child: Container(
          width: cellSize * 0.5,
          height: cellSize * 0.5,
          decoration: BoxDecoration(shape: BoxShape.circle, color: color),
        ),
      ),
      _ => null,
    };
  }

  Widget _selectedMcoCellOverlay(
    Position position,
    Set<Position> footprint,
    double cellSize,
  ) {
    final borderWidth = (cellSize * 0.055).clamp(2.0, 4.0);
    const color = Color(0xFFFFC107);
    final side = BorderSide(color: color, width: borderWidth);
    return IgnorePointer(
      child: DecoratedBox(
        decoration: BoxDecoration(
          border: Border(
            left: footprint.contains(Position(position.x - 1, position.y))
                ? BorderSide.none
                : side,
            right: footprint.contains(Position(position.x + 1, position.y))
                ? BorderSide.none
                : side,
            top: footprint.contains(Position(position.x, position.y - 1))
                ? BorderSide.none
                : side,
            bottom: footprint.contains(Position(position.x, position.y + 1))
                ? BorderSide.none
                : side,
          ),
        ),
      ),
    );
  }

  Widget _buildLineOfSightTargetFeedback(
    LineOfSightFeedback feedback,
    double cellSize,
  ) {
    final assetPath = game.entityKinds[feedback.kind]?.sprite;
    final child = assetPath != null
        ? Image(
            image: packService.resolvePackImage(assetPath),
            fit: BoxFit.contain,
            errorBuilder: (_, __, ___) => Icon(
              Icons.auto_awesome,
              color: Colors.amber.shade600,
              size: cellSize * 0.58,
            ),
          )
        : Icon(
            Icons.auto_awesome,
            color: Colors.amber.shade600,
            size: cellSize * 0.58,
          );

    return Positioned(
      left: feedback.target.x * cellSize,
      top: feedback.target.y * cellSize,
      width: cellSize,
      height: cellSize,
      child: IgnorePointer(
        child: Center(
          child: Transform.scale(
            scale: 1.22,
            child: DecoratedBox(
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                boxShadow: [
                  BoxShadow(
                    color: Colors.amber.withValues(alpha: 0.6),
                    blurRadius: cellSize * 0.22,
                    spreadRadius: cellSize * 0.04,
                  ),
                ],
              ),
              child: SizedBox(
                width: cellSize * 0.78,
                height: cellSize * 0.78,
                child: child,
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildAvatarLayer(double cellSize, AvatarMotion? motion) {
    final avatar = avatarPositionOverride != null
        ? state.avatar.copyWith(position: avatarPositionOverride)
        : state.avatar;
    return Positioned.fill(
      child: Stack(
        children: [
          _buildAvatar(avatar, cellSize, motion: motion),
          _buildAvatarAttachments(cellSize, motion),
        ],
      ),
    );
  }

  Widget _buildAvatarAttachments(double cellSize, AvatarMotion? motion) {
    final position = avatarPositionOverride ?? state.avatar.position!;
    final entities =
        avatarAttachmentsOverride ?? avatarAttachedEntities(state, game);
    return Positioned(
      left: (motion?.x ?? position.x.toDouble()) * cellSize,
      top: (motion?.y ?? position.y.toDouble()) * cellSize,
      width: cellSize,
      height: cellSize,
      child: IgnorePointer(
        child: Stack(
          fit: StackFit.expand,
          children: [
            for (final entity in entities)
              _Cell(
                x: position.x,
                y: position.y,
                state: state,
                game: game,
                packService: packService,
                cellSize: cellSize,
                entityOverride: entity,
              ),
          ],
        ),
      ),
    );
  }

  Widget _mcoFallback(
    Position pos,
    MultiCellObjectInstance mco,
    Position? exitPos,
    double cellSize,
  ) {
    final cellSet = mco.cells.toSet();
    final isExit = pos == exitPos;
    return CustomPaint(
      painter: _PipeCellPainter(
        openLeft: cellSet.contains(Position(pos.x - 1, pos.y)),
        openRight: cellSet.contains(Position(pos.x + 1, pos.y)),
        openUp: cellSet.contains(Position(pos.x, pos.y - 1)),
        openDown: cellSet.contains(Position(pos.x, pos.y + 1)) || isExit,
        isExit: isExit,
      ),
    );
  }

  Widget _buildOverlay(OverlayCursor overlay, double cellSize) {
    return Positioned(
      left: overlay.x * cellSize,
      top: overlay.y * cellSize,
      width: overlay.width * cellSize,
      height: overlay.height * cellSize,
      child: IgnorePointer(
        child: Container(
          decoration: BoxDecoration(
            border: Border.all(
              color: Colors.amber.withOpacity(0.9),
              width: 2.5,
            ),
            color: Colors.amber.withOpacity(0.08),
            borderRadius: BorderRadius.circular(3),
          ),
        ),
      ),
    );
  }

  Widget _buildSelectionRing(Position pos, double cellSize, String keyPrefix) {
    return Positioned(
      key: ValueKey('$keyPrefix-${pos.x}-${pos.y}'),
      left: pos.x * cellSize,
      top: pos.y * cellSize,
      width: cellSize,
      height: cellSize,
      child: IgnorePointer(
        child: Padding(
          padding: EdgeInsets.all(cellSize * 0.08),
          child: DecoratedBox(
            decoration: BoxDecoration(
              border: Border.all(
                color: const Color(0xFFFFD45A),
                width: max(2.0, cellSize * 0.045),
              ),
              borderRadius: BorderRadius.circular(cellSize * 0.18),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildCascadeFeedback(
    Position pos,
    CascadeCellFeedback feedback,
    double cellSize,
  ) {
    final (color, label) = switch (feedback.kind) {
      CascadePlaybackKind.clickCharge => (
        _themeEffectColor(
          packService.theme,
          'cascade_click',
          const Color(0xFF64D8FF),
        ),
        '+${feedback.delta}',
      ),
      CascadePlaybackKind.incomingCharge => (
        _themeEffectColor(
          packService.theme,
          'cascade_incoming',
          const Color(0xFF83F28F),
        ),
        '+${feedback.delta}',
      ),
      CascadePlaybackKind.explosion => (
        _themeEffectColor(
          packService.theme,
          'cascade_explosion',
          const Color(0xFFFFA726),
        ),
        '✶',
      ),
    };
    return Positioned(
      key: ValueKey('cascade-${feedback.pulseId}-${pos.x}-${pos.y}'),
      left: pos.x * cellSize,
      top: pos.y * cellSize,
      width: cellSize,
      height: cellSize,
      child: IgnorePointer(
        child: TweenAnimationBuilder<double>(
          tween: Tween(begin: 0, end: 1),
          duration: cascadePulseDuration,
          builder: (context, progress, child) {
            final opacity = progress < 0.5 ? progress * 2 : (1 - progress) * 2;
            final scale = 0.78 + progress * 0.34;
            return Opacity(
              opacity: opacity.clamp(0.0, 1.0),
              child: Transform.scale(scale: scale, child: child),
            );
          },
          child: Padding(
            padding: EdgeInsets.all(cellSize * 0.06),
            child: DecoratedBox(
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: color.withValues(alpha: 0.18),
                border: Border.all(
                  color: color,
                  width: max(2.0, cellSize * 0.055),
                ),
                boxShadow: [
                  BoxShadow(
                    color: color.withValues(alpha: 0.55),
                    blurRadius: cellSize * 0.16,
                    spreadRadius: cellSize * 0.025,
                  ),
                ],
              ),
              child: Align(
                alignment: feedback.kind == CascadePlaybackKind.explosion
                    ? Alignment.center
                    : Alignment.topRight,
                child: Container(
                  margin: EdgeInsets.all(cellSize * 0.03),
                  padding: EdgeInsets.symmetric(
                    horizontal: cellSize * 0.075,
                    vertical: cellSize * 0.015,
                  ),
                  decoration: BoxDecoration(
                    color: const Color(0xFF17212B).withValues(alpha: 0.88),
                    borderRadius: BorderRadius.circular(cellSize * 0.12),
                  ),
                  child: Text(
                    label,
                    style: TextStyle(
                      color: color,
                      fontSize:
                          cellSize *
                          (feedback.kind == CascadePlaybackKind.explosion
                              ? 0.38
                              : 0.23),
                      height: 1,
                      fontWeight: FontWeight.w900,
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  /// Draws a sprite strip, pulses a sprite, or exchanges two value labels.
  ///
  /// The strip is laid out left to right; frame `i` is shown by sliding the
  /// full-width image left by `i` cell widths inside a clip the size of one
  /// cell. `scale` lets an effect spill outside its cell (a burst usually
  /// reads better slightly larger than the tile it fires on).
  Widget _buildCellEffect(CellEffectPlayback effect, double cellSize) {
    final def = effect.def;
    final paths = def.framePaths;
    final imagePath = effect.showLossImage
        ? def.lossImage
        : (paths != null && paths.isNotEmpty
              ? paths[effect.frameIndex.clamp(0, paths.length - 1)]
              : null);
    if (imagePath != null) {
      final size = cellSize * def.scale;
      final inset = (cellSize - size) / 2;
      return Positioned(
        left: effect.position.x * cellSize + inset,
        top: effect.position.y * cellSize + inset,
        width: size,
        height: size,
        child: IgnorePointer(
          child: Image(
            image: packService.resolvePackImage(imagePath),
            fit: BoxFit.cover,
            errorBuilder: (_, __, ___) => const SizedBox.shrink(),
          ),
        ),
      );
    }
    if (def.animation == 'exchange' && effect.targetPosition != null) {
      final source = effect.position;
      final target = effect.targetPosition!;
      final t = Curves.easeInOut.transform(
        (effect.frameIndex / max(1, def.frames - 1)).clamp(0.0, 1.0),
      );
      final tint = cellNamedColor(
        def.color ?? 'purple',
        palette: packService.theme?.palette,
      );
      final size = cellSize * 0.52;
      Widget valueAt(Position from, Position to, Object? value, String key) {
        final dx = (to.x - from.x).toDouble();
        final dy = (to.y - from.y).toDouble();
        final distance = max(1.0, sqrt(dx * dx + dy * dy));
        final arc = sin(pi * t) * cellSize * 0.35;
        final x = (from.x + dx * t + 0.5) * cellSize - dy / distance * arc;
        final y = (from.y + dy * t + 0.5) * cellSize + dx / distance * arc;
        return Positioned(
          key: ValueKey(key),
          left: x - size / 2,
          top: y - size / 2,
          width: size,
          height: size,
          child: DecoratedBox(
            decoration: BoxDecoration(
              color: const Color(0xFFF9F4FF),
              shape: BoxShape.circle,
              boxShadow: [
                BoxShadow(
                  color: tint.withValues(alpha: 0.6),
                  blurRadius: cellSize * 0.2,
                ),
              ],
            ),
            child: Center(
              child: Text(
                '$value',
                style: TextStyle(
                  color: tint,
                  fontWeight: FontWeight.bold,
                  fontSize: cellSize * 0.38,
                ),
              ),
            ),
          ),
        );
      }

      return Positioned.fill(
        child: Stack(
          clipBehavior: Clip.none,
          children: [
            // Cover the already-committed labels until both old values land.
            for (final pos in [source, target])
              Positioned(
                left: (pos.x + 0.25) * cellSize,
                top: (pos.y + 0.25) * cellSize,
                width: cellSize * 0.5,
                height: cellSize * 0.5,
                child: DecoratedBox(
                  decoration: BoxDecoration(
                    color: const Color(0xFFF9F4FF),
                    shape: BoxShape.circle,
                    boxShadow: [
                      BoxShadow(
                        color: tint.withValues(alpha: 0.5),
                        blurRadius: cellSize * 0.2,
                      ),
                    ],
                  ),
                ),
              ),
            valueAt(source, target, effect.firstValue, 'exchange-first-value'),
            valueAt(
              target,
              source,
              effect.secondValue,
              'exchange-second-value',
            ),
          ],
        ),
      );
    }
    if (def.animation == 'pulse') {
      if (def.sheet == null) return const SizedBox.shrink();
      final lastFrame = max(1, def.frames - 1);
      final phase = effect.frameIndex / lastFrame;
      final scale = 1 + (def.scale - 1) * sin(pi * phase);
      return Positioned(
        left: effect.position.x * cellSize,
        top: effect.position.y * cellSize,
        width: cellSize,
        height: cellSize,
        child: IgnorePointer(
          child: Transform.scale(
            scale: scale,
            child: Image(
              image: packService.resolvePackImage(def.sheet!),
              fit: BoxFit.contain,
              errorBuilder: (_, __, ___) => const SizedBox.shrink(),
            ),
          ),
        ),
      );
    }
    final size = cellSize * def.scale;
    if (def.sheet == null) return const SizedBox.shrink();
    final inset = (cellSize - size) / 2;
    final frames = def.frames < 1 ? 1 : def.frames;
    final frame = effect.frameIndex.clamp(0, frames - 1);

    return Positioned(
      left: effect.position.x * cellSize + inset,
      top: effect.position.y * cellSize + inset,
      width: size,
      height: size,
      child: IgnorePointer(
        child: ClipRect(
          child: Stack(
            clipBehavior: Clip.hardEdge,
            children: [
              Positioned(
                left: -frame * size,
                top: 0,
                width: size * frames,
                height: size,
                child: Image(
                  image: packService.resolvePackImage(def.sheet!),
                  fit: BoxFit.fill,
                  filterQuality: FilterQuality.medium,
                  errorBuilder: (_, __, ___) => const SizedBox.shrink(),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildAnimOverlay(Position pos, String dslPath, double cellSize) {
    return Positioned(
      left: pos.x * cellSize,
      top: pos.y * cellSize,
      width: cellSize,
      height: cellSize,
      child: IgnorePointer(
        child: Image(
          image: packService.resolvePackImage(dslPath),
          fit: BoxFit.cover,
          errorBuilder: (_, __, ___) => Image.asset(
            packService.resolveSprite(dslPath),
            fit: BoxFit.cover,
          ),
        ),
      ),
    );
  }

  Widget _buildFloatingNumber(
    FloatingNumberFeedback feedback,
    double cellSize,
  ) {
    final label = feedback.delta > 0
        ? '+${feedback.delta}'
        : '${feedback.delta}';
    return Positioned(
      key: ValueKey('floating-number-${feedback.id}'),
      left: feedback.position.x * cellSize,
      top: feedback.position.y * cellSize,
      width: cellSize,
      height: cellSize,
      child: TweenAnimationBuilder<double>(
        tween: Tween(begin: 0, end: 1),
        duration: const Duration(milliseconds: 650),
        builder: (context, progress, child) => Opacity(
          opacity: (1 - progress).clamp(0.0, 1.0),
          child: Transform.translate(
            offset: Offset(0, -cellSize * progress * 0.55),
            child: child,
          ),
        ),
        child: Center(
          child: Text(
            label,
            style: TextStyle(
              color: feedback.delta < 0
                  ? const Color(0xFFC62828)
                  : const Color(0xFF2E7D32),
              fontSize: cellSize * 0.34,
              fontWeight: FontWeight.w900,
              shadows: const [
                Shadow(color: Colors.white, blurRadius: 5),
                Shadow(color: Colors.white, blurRadius: 2),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildAvatar(
    AvatarState avatar,
    double cellSize, {
    AvatarMotion? motion,
  }) {
    final direction = avatar.facing.toJson();
    final avatarTheme = packService.theme?.avatar;
    final themed = resolveAvatarSpriteChoice(
      avatarTheme,
      direction,
      moving: motion != null,
      progress: motion?.progress ?? 0,
      cellState: _avatarCellState(avatarTheme, avatar.position),
    );
    if (!themed.visible) return const SizedBox.shrink();

    final fallbackAssetPath = packService.resolveAvatarSprite(
      _avatarSpriteFile(direction),
    );
    final slot = avatar.inventory.slot;
    final walkPhase = motion?.progress ?? 0;
    final bob =
        -sin(pi * walkPhase) * (packService.theme?.avatar?.walkBob ?? 0);
    final tilt =
        sin(2 * pi * walkPhase) *
        (packService.theme?.avatar?.walkTiltDegrees ?? 0) *
        pi /
        180;

    // When an overlay exists, center the avatar at the overlay's midpoint.
    final overlay = state.overlay;
    final double left, top, size;
    if (overlay != null) {
      size = cellSize * 0.9;
      left = (overlay.x + overlay.width / 2) * cellSize - size / 2;
      top = (overlay.y + overlay.height / 2) * cellSize - size / 2;
    } else {
      final pos = avatar.position!;
      size = cellSize;
      // Mid-step the avatar sits between cells; at rest it sits on one.
      left = (motion?.x ?? pos.x.toDouble()) * cellSize;
      top = (motion?.y ?? pos.y.toDouble()) * cellSize;
    }

    return Positioned(
      left: left,
      top: top,
      width: size,
      height: size,
      child: Transform.translate(
        offset: Offset(0, bob),
        child: Transform.rotate(
          angle: tilt,
          child: Stack(
            children: [
              Transform.flip(
                flipX: themed.mirrorHorizontally,
                child: themed.path != null
                    ? Image(
                        image: packService.resolvePackImage(themed.path!),
                        fit: BoxFit.contain,
                        errorBuilder: (_, __, ___) =>
                            _buildFallbackAvatar(fallbackAssetPath, size),
                      )
                    : _buildFallbackAvatar(fallbackAssetPath, size),
              ),
              if (slot != null) _buildInventoryBadge(slot, size),
            ],
          ),
        ),
      ),
    );
  }

  /// The theme's `cellStates` entry for the topmost entity kind on the
  /// avatar's cell, if any (e.g. an avatar standing in water → wading).
  String? _avatarCellState(AvatarThemeDef? theme, Position? pos) {
    final cellStates = theme?.cellStates;
    if (cellStates == null || cellStates.isEmpty || pos == null) return null;
    for (final layerId in resolveBoardLayerOrder(game).reversed) {
      final kind = state.board.getEntity(layerId, pos)?.kind;
      final cellState = cellStates[kind];
      if (cellState != null) return cellState;
    }
    return null;
  }

  Widget _buildFallbackAvatar(String assetPath, double size) {
    return Image.asset(
      assetPath,
      fit: BoxFit.contain,
      errorBuilder: (_, __, ___) => Container(
        decoration: BoxDecoration(
          color: Colors.pink.shade200,
          shape: BoxShape.circle,
        ),
        child: Icon(Icons.pets, size: size * 0.6, color: Colors.white),
      ),
    );
  }

  Widget _buildInventoryBadge(String itemKind, double cellSize) {
    final badgeSize = cellSize * 0.38;
    final sprite = game.entityKinds[itemKind]?.sprite;
    return Positioned(
      right: 0,
      top: 0,
      width: badgeSize,
      height: badgeSize,
      child: sprite != null
          ? Image.asset(
              packService.resolveSprite(sprite),
              fit: BoxFit.contain,
              errorBuilder: (_, __, ___) =>
                  Icon(Icons.auto_awesome, size: badgeSize * 0.7),
            )
          : Icon(Icons.auto_awesome, size: badgeSize * 0.7),
    );
  }

  String _avatarSpriteFile(String direction) {
    switch (direction) {
      case 'up':
        return 'rabbit_walking_up_1.png';
      case 'down':
        return 'rabbit_walking_down_1.png';
      case 'left':
        return 'rabbit_walking_left_1.png';
      default:
        return 'rabbit_looking_right.png';
    }
  }
}

class _LineOfSightFeedbackPainter extends CustomPainter {
  final List<LineOfSightFeedback> feedbacks;
  final double cellSize;

  final bool avatarSightPulse;

  const _LineOfSightFeedbackPainter(
    this.feedbacks,
    this.cellSize,
    this.avatarSightPulse,
  );

  @override
  void paint(Canvas canvas, Size size) {
    final avatarPaint = Paint()
      ..color = const Color(0xFFFF3030).withValues(alpha: 0.9)
      ..strokeWidth = (cellSize * 0.035).clamp(1.5, 3.0)
      ..strokeCap = StrokeCap.round;
    final targetPaint = Paint()
      ..color = const Color(0xFFFFD54F).withValues(alpha: 0.9)
      ..strokeWidth = (cellSize * 0.075).clamp(3.0, 7.0)
      ..strokeCap = StrokeCap.round;
    final targetGlow = Paint()
      ..color = const Color(0xFFFFF176).withValues(alpha: 0.32)
      ..strokeWidth = (cellSize * 0.19).clamp(8.0, 16.0)
      ..strokeCap = StrokeCap.round;

    for (final feedback in feedbacks) {
      final source = Offset(
        (feedback.source.x + 0.5) * cellSize,
        (feedback.source.y + 0.5) * cellSize,
      );
      final target = Offset(
        (feedback.target.x + 0.5) * cellSize,
        (feedback.target.y + 0.5) * cellSize,
      );
      if (avatarSightPulse && feedback.kind == 'avatar') {
        canvas.drawLine(source, target, avatarPaint);
      } else {
        canvas.drawLine(source, target, targetGlow);
        canvas.drawLine(source, target, targetPaint);
      }
    }
  }

  @override
  bool shouldRepaint(covariant _LineOfSightFeedbackPainter oldDelegate) {
    return oldDelegate.feedbacks != feedbacks ||
        oldDelegate.cellSize != cellSize ||
        oldDelegate.avatarSightPulse != avatarSightPulse;
  }
}

/// Draws what the player's available actions would do, before they commit:
/// a marker on every cell they can act on, and an outline around the cells the
/// pointed-at action would set in motion.
///
/// The outline strokes only the boundary of the moving group, so it reads as
/// one piece — which is how it will actually behave when it goes.
class _ActionPreviewPainter extends CustomPainter {
  final Map<Position, Set<Position>> previews;
  final Position? hovered;
  final double cellSize;

  const _ActionPreviewPainter(this.previews, this.hovered, this.cellSize);

  static const _live = Color(0xFFFFB74D);
  static const _inert = Color(0xFF7C8DA6);

  /// The group to outline: whatever is pointed at, or — when nothing is, and
  /// exactly one available action would move anything — that one, so the
  /// common case is legible without a pointer at all. Ambiguity is left to
  /// the player to resolve by pointing.
  Set<Position>? get _focus {
    if (hovered != null) return previews[hovered];
    Set<Position>? only;
    for (final entry in previews.entries) {
      if (entry.value.isEmpty) continue;
      if (only != null) return null;
      only = entry.value;
    }
    return only;
  }

  @override
  void paint(Canvas canvas, Size size) {
    final focus = _focus;
    if (focus != null && focus.isNotEmpty) {
      final fill = Paint()..color = _live.withValues(alpha: 0.15);
      final stroke = Paint()
        ..color = _live
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2
        ..strokeCap = StrokeCap.square;
      for (final p in focus) {
        final l = p.x * cellSize;
        final t = p.y * cellSize;
        canvas.drawRect(Rect.fromLTWH(l, t, cellSize, cellSize), fill);
        if (!focus.contains(Position(p.x, p.y - 1))) {
          canvas.drawLine(Offset(l, t), Offset(l + cellSize, t), stroke);
        }
        if (!focus.contains(Position(p.x, p.y + 1))) {
          canvas.drawLine(
            Offset(l, t + cellSize),
            Offset(l + cellSize, t + cellSize),
            stroke,
          );
        }
        if (!focus.contains(Position(p.x - 1, p.y))) {
          canvas.drawLine(Offset(l, t), Offset(l, t + cellSize), stroke);
        }
        if (!focus.contains(Position(p.x + 1, p.y))) {
          canvas.drawLine(
            Offset(l + cellSize, t),
            Offset(l + cellSize, t + cellSize),
            stroke,
          );
        }
      }
    }

    // Filled where the action would release something, hollow where it would
    // only remove the cell itself and leave the structure standing.
    final radius = (cellSize * 0.11).clamp(2.0, 7.0);
    for (final entry in previews.entries) {
      final moves = entry.value.isNotEmpty;
      canvas.drawCircle(
        Offset(
          entry.key.x * cellSize + cellSize / 2,
          entry.key.y * cellSize + cellSize / 2,
        ),
        radius,
        Paint()
          ..color = moves ? _live : _inert
          ..style = moves ? PaintingStyle.fill : PaintingStyle.stroke
          ..strokeWidth = 1.5,
      );
    }
  }

  @override
  bool shouldRepaint(covariant _ActionPreviewPainter oldDelegate) =>
      oldDelegate.previews != previews ||
      oldDelegate.hovered != hovered ||
      oldDelegate.cellSize != cellSize;
}

/// Single cell dividers, with outer bevels around a solid region's perimeter.
Border cellSurfaceBorder(
  LevelState state,
  Position pos,
  Map<String, dynamic> style, {
  Map<String, String>? palette,
}) {
  final solidKind = style['solidKind'] as String?;
  bool solid(int x, int y) =>
      solidKind != null &&
      state.board.getEntity('ground', Position(x, y))?.kind == solidKind;
  Color color(String key, String fallback) =>
      _parsePaletteHex((style[key] as String?) ?? palette?[key] ?? fallback)!;
  final edgeWidth = (style['edgeWidth'] as num?)?.toDouble() ?? 2.5;
  final light = BorderSide(
    color: color('edgeLight', '#CCCCCC'),
    width: edgeWidth,
  );
  final dark = BorderSide(
    color: color('edgeDark', '#444444'),
    width: edgeWidth,
  );
  final grout = BorderSide(
    color: color('lineColor', '#888888'),
    width: (style['lineWidth'] as num?)?.toDouble() ?? 1.1,
  );
  final dividerWidth = (style['solidLineWidth'] as num?)?.toDouble() ?? 0;
  final divider = dividerWidth > 0
      ? BorderSide(
          color: color('solidLineColor', '#666666'),
          width: dividerWidth,
        )
      : BorderSide.none;
  if (solid(pos.x, pos.y)) {
    return Border(
      top: solid(pos.x, pos.y - 1) ? BorderSide.none : light,
      left: solid(pos.x - 1, pos.y) ? BorderSide.none : light,
      right: solid(pos.x + 1, pos.y) ? divider : dark,
      bottom: solid(pos.x, pos.y + 1) ? divider : dark,
    );
  }
  return Border(
    top: pos.y == 0 ? grout : BorderSide.none,
    left: pos.x == 0 ? grout : BorderSide.none,
    right: solid(pos.x + 1, pos.y) ? BorderSide.none : grout,
    bottom: solid(pos.x, pos.y + 1) ? BorderSide.none : grout,
  );
}

class _Cell extends StatelessWidget {
  final int x, y;
  final LevelState state;
  final GameDefinition game;
  final PackService packService;
  final double cellSize;
  final bool skipGround;
  final Map<Position, String> actorFacingAt;
  final Map<String, Map<Position, String>> otherFacingAt;
  final Color? floodedColorOverride;

  /// The support switch overlay will draw this layer's plate above occupants.
  final String? switchPlateLayer;

  /// When set, the cell draws this entity alone and ignores the board — used
  /// for entities in flight, which sit between cells and so belong to no cell.
  final EntityInstance? entityOverride;

  /// Per-headKind ordered travel path, used to resolve `connectedBody`
  /// sprites (see [connectedBodySpritePath]). Empty when the pack declares
  /// no connected-body kinds.
  final Map<String, List<Position>> bodyPaths;

  const _Cell({
    required this.x,
    required this.y,
    required this.state,
    required this.game,
    required this.packService,
    required this.cellSize,
    this.skipGround = false,
    this.actorFacingAt = const {},
    this.otherFacingAt = const {},
    this.floodedColorOverride,
    this.entityOverride,
    this.bodyPaths = const {},
    this.switchPlateLayer,
  });

  @override
  Widget build(BuildContext context) {
    if (entityOverride case final entity?) return _entity(entity, null);
    final pos = Position(x, y);
    final groundEntity = state.board.getEntity('ground', pos);
    if (groundEntity?.kind == 'void' && !skipGround) {
      final background = _voidBackground(groundEntity!);
      // Open air can still carry something worth seeing — a target marker
      // painted on the floor below, an actor crossing a gap. Keep the void
      // backdrop and stack those on top rather than hiding them.
      final overlays = _overlayLayers
          .where((id) => state.board.getEntity(id, pos) != null)
          .toList();
      if (overlays.isEmpty) return background;
      return SizedBox(
        width: cellSize,
        height: cellSize,
        child: Stack(
          children: [background, for (final id in overlays) _layer(id, pos)],
        ),
      );
    }
    final layerOrder = resolveBoardLayerOrder(game);
    final gridStyle =
        packService.presentation?['grid'] as Map<String, dynamic>?;
    final border = gridStyle != null
        ? cellSurfaceBorder(
            state,
            pos,
            gridStyle,
            palette: packService.theme?.palette,
          )
        : const Border.fromBorderSide(
            BorderSide(color: Colors.black12, width: 0.5),
          );
    return Stack(
      fit: StackFit.expand,
      children: [
        for (final layerId in layerOrder)
          if (layerId == 'ground' && !skipGround) _layer(layerId, pos),
        // Column-guide boards draw their own frame, so cells stay borderless.
        if (packService.theme?.boardStyle?.columnGuides != true)
          IgnorePointer(
            child: DecoratedBox(decoration: BoxDecoration(border: border)),
          ),
        for (final layerId in layerOrder)
          if (layerId != 'ground') _layer(layerId, pos),
      ],
    );
  }

  /// Everything drawn above `ground`, in the order the pack declares it.
  Iterable<String> get _overlayLayers =>
      resolveBoardLayerOrder(game).where((id) => id != 'ground');

  /// How an open-air cell is drawn when nothing else occupies it.
  Widget _voidBackground(EntityInstance groundEntity) {
    final kindDef = game.entityKinds['void'];
    final spritePath = resolveEntitySpritePath(kindDef, groundEntity);
    if (spritePath != null) {
      return Image(
        image: packService.resolvePackImage(spritePath),
        width: cellSize,
        height: cellSize,
        fit: BoxFit.cover,
        errorBuilder: (_, __, ___) => Image.asset(
          packService.resolveSprite(spritePath),
          width: cellSize,
          height: cellSize,
          fit: BoxFit.cover,
        ),
      );
    }
    // Sprite-backed ground frames voids naturally, so leave them transparent.
    // Resolve the declared ground default; older packs may use `empty`.
    final groundLayers = game.layers.where((layer) => layer.id == 'ground');
    final defaultGround = groundLayers.isEmpty
        ? null
        : groundLayers.first.defaultKind;
    final groundSprite =
        game.entityKinds[defaultGround]?.sprite ??
        game.entityKinds['empty']?.sprite;
    if (groundSprite == null) {
      return Container(
        width: cellSize,
        height: cellSize,
        color: const Color(0xFFB0B0B0),
      );
    }
    return const SizedBox.shrink();
  }

  Widget _layer(String layerId, Position pos) {
    if (layerId == switchPlateLayer) return const SizedBox.shrink();
    final entity = state.board.getEntity(layerId, pos);
    if (entity == null) return const SizedBox.shrink();
    if (state.avatar.enabled &&
        state.avatar.position == pos &&
        game.entityKinds[entity.kind]?.display?['followAvatar'] == true) {
      return const SizedBox.shrink();
    }

    // When a kind declares "groundBeneath": true (top-level, or nested in a
    // `display` block — the older form, kept for existing packs), render the
    // layer's default entity sprite first so water shows through transparent
    // areas of the sprite (e.g. circular body segments on the ground layer),
    // or a solid terrain sprite (a wall, a placed reflector) still shows the
    // floor texture behind it instead of bare canvas.
    final kindDef = game.entityKinds[entity.kind];
    if (kindDef?.groundBeneath == true ||
        kindDef?.display?['groundBeneath'] == true) {
      final matching = game.layers.where((l) => l.id == layerId);
      final defaultKind = matching.isEmpty ? null : matching.first.defaultKind;
      if (defaultKind != null && defaultKind != entity.kind) {
        final defKindDef = game.entityKinds[defaultKind];
        final defSpritePath = resolveEntitySpritePath(
          defKindDef,
          EntityInstance(defaultKind),
        );
        if (defSpritePath != null) {
          final defWidget = Image(
            image: packService.resolvePackImage(defSpritePath),
            width: cellSize,
            height: cellSize,
            fit: BoxFit.cover,
            errorBuilder: (_, __, ___) => Image.asset(
              packService.resolveSprite(defSpritePath),
              width: cellSize,
              height: cellSize,
              fit: BoxFit.cover,
            ),
          );
          return Stack(children: [defWidget, _entity(entity, layerId, pos)]);
        }
      }
    }

    return _entity(entity, layerId, pos);
  }

  Widget _entity(EntityInstance entity, String? layerId, [Position? pos]) {
    final kindDef = game.entityKinds[entity.kind];
    final facingDirection = pos == null
        ? null
        : actorIdleFacing(
            entity,
            pos,
            layerId == 'actors'
                ? actorFacingAt
                : (otherFacingAt[layerId] ?? const {}),
          );
    // A `connectedBody` kind (e.g. the snake's trail) picks its sprite from
    // which of its neighbors are its actual predecessor/successor along the
    // owning actor's travel path, so adjacent segments connect into one
    // continuous shape instead of each showing an isolated static sprite. A
    // `connectedHead` kind (the snake's own head) does the same trick in
    // reverse, picking a `_up`/`_down`/`_left`/`_right` variant of the same
    // static head art so it connects flush to the first body segment.
    String? onTagSprite;
    if (pos != null && kindDef?.display?['spriteWhenOnTag'] is Map) {
      final tagMap = kindDef!.display!['spriteWhenOnTag'] as Map;
      for (final otherLayer in state.board.layers.values) {
        final other = otherLayer.getAt(pos);
        if (other == null) continue;
        for (final entry in tagMap.entries) {
          if (entry.key is String &&
              entry.value is String &&
              game.hasTag(other.kind, entry.key as String)) {
            onTagSprite = entry.value as String;
            break;
          }
        }
        if (onTagSprite != null) break;
      }
    }
    final spritePath =
        onTagSprite ??
        (pos != null
            ? connectedBodySpritePath(kindDef, pos, bodyPaths)
            : null) ??
        (pos != null
            ? connectedHeadSpritePath(kindDef, entity, pos, bodyPaths)
            : null) ??
        resolveEntitySpritePath(
          kindDef,
          entity,
          facingDirection: facingDirection,
        );
    if (spritePath != null) {
      // Try pack-specific path first; fall back to gridponder-base for shared sprites.
      final spriteWidget = Image(
        image: packService.resolvePackImage(spritePath),
        width: cellSize,
        height: cellSize,
        fit: BoxFit.cover,
        errorBuilder: (_, __, ___) => Image.asset(
          packService.resolveSprite(spritePath),
          width: cellSize,
          height: cellSize,
          fit: BoxFit.cover,
          errorBuilder: (_, __, ___) => _fallback(entity),
        ),
      );
      final glowWhen = kindDef?.display?['glowWhen'];
      final singleVariableMatches =
          glowWhen is Map &&
          glowWhen['variable'] is String &&
          state.variables.containsKey(glowWhen['variable']) &&
          state.variables[glowWhen['variable']] == glowWhen['equals'];
      final allVariables = glowWhen is Map ? glowWhen['allVariables'] : null;
      final allVariablesMatch =
          allVariables is Map &&
          allVariables.isNotEmpty &&
          allVariables.entries.every(
            (entry) =>
                state.variables.containsKey(entry.key) &&
                state.variables[entry.key] == entry.value,
          );
      final isGlowing = singleVariableMatches || allVariablesMatch;
      final paintedSprite = isGlowing
          ? Stack(
              children: [
                Center(
                  child: Container(
                    width: cellSize * 0.55,
                    height: cellSize * 0.55,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      boxShadow: [
                        BoxShadow(
                          color: cellNamedColor(
                            kindDef?.display?['glowColor'] as String? ?? 'blue',
                            palette: packService.theme?.palette,
                          ).withValues(alpha: 0.65),
                          blurRadius: cellSize * 0.32,
                          spreadRadius: cellSize * 0.05,
                        ),
                      ],
                    ),
                  ),
                ),
                spriteWidget,
              ],
            )
          : spriteWidget;
      // If the display block declares overlay:true, render it on top of the sprite.
      final display = kindDef?.display;
      if (display != null && display['overlay'] == true) {
        final overlayWidget = _renderFromDisplay(display, entity);
        if (overlayWidget != null) {
          return Stack(children: [paintedSprite, overlayWidget]);
        }
      }
      return paintedSprite;
    }
    return _fallback(entity);
  }

  Widget _fallback(EntityInstance entity) {
    final kind = entity.kind;
    final kindDef = game.entityKinds[kind];
    final display = kindDef?.display;
    if (display != null) {
      final widget = _renderFromDisplay(display, entity);
      if (widget != null) return widget;
    }

    final color = _color(kind, entity);
    return Container(
      color: color,
      alignment: Alignment.center,
      child: switch (kind) {
        _ => null,
      },
    );
  }

  Color _color(String kind, EntityInstance entity) {
    if (kind == 'cell_flooded' && floodedColorOverride != null) {
      return floodedColorOverride!;
    }
    if (kind.startsWith('cell_')) return _namedColor(kind.substring(5));
    if (kind == 'number') {
      final v = (entity.param('value') as int?) ?? 0;
      return _numberColor(v);
    }
    if (kind.startsWith('num_')) {
      return _numberColor(int.tryParse(kind.substring(4)) ?? 0);
    }
    return switch (kind) {
      'empty' => const Color(0xFFF5F0E8),
      'wall' => const Color(0xFF546E7A),
      'water' => const Color(0xFF64B5F6),
      'ice' => const Color(0xFFB3E5FC),
      'bridge' => const Color(0xFF8D6E63),
      'void' => Colors.black87,
      'rock' => const Color(0xFF9E9E9E),
      'wood' => const Color(0xFFFF9800),
      'metal_crate' => const Color(0xFF78909C),
      'torch' => const Color(0xFFFFEB3B),
      'pickaxe' => const Color(0xFF795548),
      'portal' => const Color(0xFFCE93D8),
      _ => const Color(0xFFF8BBD9),
    };
  }

  Color _namedColor(String name) =>
      cellNamedColor(name, palette: packService.theme?.palette);

  Color _numberColor(int v) =>
      HSLColor.fromAHSL(1.0, (v * 37 % 360).toDouble(), 0.6, 0.45).toColor();

  /// Renders an entity using a `display` block from its kind def. Returns
  /// null when [display] doesn't specify a recognised type (caller falls
  /// back to legacy procedural paths). Sole pack-visible vocabulary, so
  /// the renderer doesn't have to recognise specific entity-kind names.
  Widget? _renderFromDisplay(
    Map<String, dynamic> display,
    EntityInstance entity,
  ) {
    final type = display['type'] as String?;
    final color = _resolveDisplayColor(display['color'], entity);
    switch (type) {
      // Legible labels and optional illustrations over a supplied sprite.
      case 'image_label':
        final label = _resolveDisplayString(display['label'], entity) ?? '';
        final badge = _resolveDisplayString(display['badge'], entity) ?? '';
        final badgeIcon = display['badgeIcon'] == 'check'
            ? Icons.check_rounded
            : null;
        final badgeLabel = display['badgeLabel'] as String? ?? 'Completed';
        final image = display['image'] as String?;
        final labelOnTop = display['labelPosition'] == 'top';
        final labelHeight = (cellSize * .18).clamp(10.0, 24.0);
        final imageSize = (display['imageSize'] as num?)?.toDouble() ?? .48;
        final palette = packService.theme?.palette;
        final labelBgColor =
            _parsePaletteHex(
              display['labelBgColor'] as String? ?? palette?['labelBackground'],
            ) ??
            Colors.black87.withValues(alpha: .75);
        final labelTextColor =
            _parsePaletteHex(
              display['labelTextColor'] as String? ?? palette?['labelText'],
            ) ??
            Colors.white;
        final badgeBgColor =
            _parsePaletteHex(
              display['badgeColor'] as String? ?? palette?['badgeBackground'],
            ) ??
            Colors.green.shade700;

        return Stack(
          children: [
            if (image != null)
              Positioned(
                right:
                    cellSize *
                    ((display['imageRight'] as num?)?.toDouble() ?? .02),
                top: max(
                  cellSize * ((display['imageTop'] as num?)?.toDouble() ?? .19),
                  labelOnTop ? labelHeight + cellSize * .07 : 0,
                ),
                child: CatalogIcon(
                  key: ValueKey('icon-${entity.kind}'),
                  pack: packService,
                  image: image,
                  size: cellSize * imageSize,
                  held: display['heldImage'] == true,
                ),
              ),
            Positioned(
              left: cellSize * .02,
              right: cellSize * .02,
              top: labelOnTop ? cellSize * .02 : null,
              bottom: labelOnTop ? null : cellSize * .025,
              height: labelHeight,
              child: Container(
                key: ValueKey('label-${entity.kind}'),
                padding: EdgeInsets.symmetric(
                  horizontal: cellSize * .03,
                  vertical: cellSize * .015,
                ),
                decoration: BoxDecoration(
                  color: display['labelBackground'] == false
                      ? Colors.transparent
                      : labelBgColor,
                  borderRadius: BorderRadius.circular(cellSize * .05),
                ),
                child: FittedBox(
                  fit: BoxFit.scaleDown,
                  child: Text(
                    label,
                    style: TextStyle(
                      fontSize: (cellSize * .12).clamp(8, 17),
                      fontWeight: FontWeight.w700,
                      color: labelTextColor,
                    ),
                  ),
                ),
              ),
            ),
            if (badge.isNotEmpty || badgeIcon != null)
              Positioned(
                right: cellSize * .03,
                top: labelOnTop ? null : cellSize * .03,
                bottom: labelOnTop ? cellSize * .03 : null,
                child: Container(
                  constraints: BoxConstraints(
                    minWidth: cellSize * .23,
                    minHeight: cellSize * .23,
                  ),
                  alignment: Alignment.center,
                  decoration: BoxDecoration(
                    color: badgeBgColor,
                    shape: BoxShape.circle,
                  ),
                  child: badgeIcon != null
                      ? Semantics(
                          label: badgeLabel,
                          child: Icon(
                            badgeIcon,
                            key: ValueKey('badge-${entity.kind}'),
                            color: Colors.white,
                            size: cellSize * .18,
                          ),
                        )
                      : Text(
                          badge,
                          style: TextStyle(
                            color: Colors.white,
                            fontSize: cellSize * .14,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                ),
              ),
          ],
        );
      // An entity that occupies state without being drawn. Used by games that
      // hide an objective the player must locate by other means (see the
      // `sonar` system): the cell still holds the entity, the renderer simply
      // has nothing to say about it. Distinct from omitting `display`
      // altogether, which falls through to the procedural palette and paints
      // an unknown kind bright pink.
      case 'none':
        return const SizedBox.shrink();
      case 'tile':
        return Container(
          margin: EdgeInsets.all(cellSize * 0.1),
          decoration: BoxDecoration(
            color: color ?? _namedColor('grey'),
            borderRadius: BorderRadius.circular(cellSize * 0.1),
            boxShadow: const [
              BoxShadow(
                color: Colors.black26,
                blurRadius: 2,
                offset: Offset(1, 1),
              ),
            ],
          ),
        );
      case 'fill':
        return Container(color: color ?? _namedColor('grey'));
      case 'circle':
        final c = color ?? _namedColor('green');
        return Center(
          child: Container(
            width: cellSize * 0.5,
            height: cellSize * 0.5,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              color: c,
              boxShadow: [BoxShadow(color: c, blurRadius: 4, spreadRadius: 1)],
            ),
          ),
        );
      // Colored circle with a text label centered inside — used to show a
      // dynamic value (e.g. @variable:moveBudget) on an actor head.
      // When overlay:true the sprite is kept; a small badge renders at
      // the bottom-right corner instead of replacing the sprite.
      case 'circle_label':
        final c = color ?? _namedColor('green');
        final labelText = _resolveDisplayString(display['label'], entity) ?? '';
        final connectionVectors = resolveDisplayConnectionVectors(
          display,
          entity,
        );
        final badgeRaw = _resolveDisplayString(display['badge'], entity) ?? '';
        final badgeMap = display['badgeMap'];
        final badgeText = badgeMap is Map && badgeMap[badgeRaw] != null
            ? badgeMap[badgeRaw].toString()
            : badgeRaw;
        final isOverlay = display['overlay'] == true;
        final badgeScale = (display['badgeScale'] as num?)?.toDouble() ?? 1;
        if (isOverlay) {
          // A badge whose label resolves to nothing (an `@param:` this
          // instance does not carry) is not drawn, so one kind can badge only
          // the cells that hold the value.
          if (labelText.isEmpty) return const SizedBox.shrink();
          return Align(
            alignment: Alignment.bottomRight,
            child: Container(
              margin: EdgeInsets.all(cellSize * 0.04),
              width:
                  cellSize *
                  0.46 *
                  badgeScale *
                  (badgeScale < 1 && labelText.length > 2 ? 1.6 : 1),
              height: cellSize * 0.46 * badgeScale,
              decoration: BoxDecoration(
                shape: badgeScale == 1 ? BoxShape.circle : BoxShape.rectangle,
                borderRadius: badgeScale == 1
                    ? null
                    : BorderRadius.circular(cellSize),
                color: Colors.black87,
                border: Border.all(color: c, width: 1.5),
              ),
              alignment: Alignment.center,
              child: FittedBox(
                fit: BoxFit.scaleDown,
                child: Padding(
                  padding: EdgeInsets.all(cellSize * 0.03),
                  child: Text(
                    labelText,
                    style: TextStyle(
                      color: Colors.white,
                      fontWeight: FontWeight.bold,
                      fontSize: cellSize * 0.26 * badgeScale,
                      shadows: const [
                        Shadow(color: Colors.black, blurRadius: 2),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          );
        }
        final diameterFactor = resolveDisplaySizeFactor(
          display,
          entity,
          fallback: connectionVectors.isEmpty ? 0.72 : 0.6,
        );
        return Stack(
          alignment: Alignment.center,
          children: [
            if (connectionVectors.isNotEmpty)
              Positioned.fill(
                child: ClipRect(
                  child: CustomPaint(
                    painter: _EmitterArmPainter(
                      color: c,
                      vectors: connectionVectors,
                    ),
                  ),
                ),
              ),
            Center(
              child: Container(
                width: cellSize * diameterFactor,
                height: cellSize * diameterFactor,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: c,
                  border: connectionVectors.isEmpty
                      ? null
                      : Border.all(
                          color: Color.lerp(c, Colors.white, 0.72)!,
                          width: max(1.0, cellSize * 0.03),
                        ),
                  boxShadow: [
                    BoxShadow(
                      color: c.withValues(alpha: 0.34),
                      blurRadius: connectionVectors.isEmpty ? 6 : 10,
                      spreadRadius: connectionVectors.isEmpty ? 1 : 1,
                    ),
                  ],
                ),
              ),
            ),
            if (labelText.isNotEmpty)
              Text(
                labelText,
                style: TextStyle(
                  color: Colors.white,
                  fontWeight: FontWeight.bold,
                  fontSize: cellSize * 0.36,
                  shadows: const [Shadow(color: Colors.black87, blurRadius: 3)],
                ),
              ),
            if (badgeText.isNotEmpty && connectionVectors.isEmpty)
              Positioned(
                left: cellSize * 0.07,
                top: cellSize * 0.07,
                child: Container(
                  constraints: BoxConstraints(minWidth: cellSize * 0.27),
                  padding: EdgeInsets.symmetric(
                    horizontal: cellSize * 0.055,
                    vertical: cellSize * 0.018,
                  ),
                  decoration: BoxDecoration(
                    color: const Color(0xE61A2230),
                    borderRadius: BorderRadius.circular(cellSize * 0.09),
                    border: Border.all(color: Colors.white70, width: 1),
                  ),
                  child: Text(
                    badgeText,
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      color: Colors.white,
                      fontSize: cellSize * 0.19,
                      height: 1,
                      fontWeight: FontWeight.w900,
                    ),
                  ),
                ),
              ),
          ],
        );
      // Dark circle with a colored border — represents a tunnel opening.
      case 'ring':
        final c = color ?? _namedColor('green');
        return Center(
          child: Container(
            width: cellSize * 0.75,
            height: cellSize * 0.75,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              color: Colors.black87,
              border: Border.all(
                color: c,
                width: (cellSize * 0.1).clamp(2.0, 8.0),
              ),
              boxShadow: [
                BoxShadow(
                  color: c.withAlpha(140),
                  blurRadius: 8,
                  spreadRadius: 2,
                ),
              ],
            ),
          ),
        );
      // Background fill with a centered circle on top — used for body segments
      // that need to match the floor color around them.
      case 'filled_circle':
        final c = color ?? _namedColor('green');
        final isOverlay = display['overlay'] == true;
        final bgColor = isOverlay
            ? Colors.transparent
            : (_resolveDisplayColor(display['bgColor'], entity) ??
                  Colors.transparent);
        return Stack(
          alignment: Alignment.center,
          children: [
            Container(color: bgColor),
            Center(
              child: Container(
                width: cellSize * 0.52,
                height: cellSize * 0.52,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: isOverlay ? c.withOpacity(0.72) : c,
                  boxShadow: [
                    BoxShadow(
                      color: c.withOpacity(0.6),
                      blurRadius: 6,
                      spreadRadius: 2,
                    ),
                  ],
                ),
              ),
            ),
          ],
        );
      case 'label':
        final labelText =
            _resolveDisplayString(display['label'], entity) ?? '?';
        final isOverlay = display['overlay'] == true;
        return Container(
          color: isOverlay ? null : (color ?? _namedColor('grey')),
          alignment: Alignment.center,
          child: Text(
            labelText,
            style: TextStyle(
              color: isOverlay
                  ? (_resolveDisplayColor(display['textColor'], entity) ??
                        Colors.black87)
                  : Colors.white,
              fontWeight: FontWeight.bold,
              fontSize: cellSize * 0.42,
              shadows: isOverlay
                  ? const [Shadow(color: Colors.white, blurRadius: 2)]
                  : null,
            ),
          ),
        );
      case 'emoji':
        final glyph = display['value'] as String? ?? '?';
        return Center(
          child: Text(glyph, style: TextStyle(fontSize: cellSize * 0.6)),
        );
      // Emoji icon stacked above a small text label — used for food items.
      // The emoji provides the visual object; the label shows the value.
      case 'emoji_label':
        final emojiGlyph = display['emoji'] as String? ?? '';
        final emojiLabel =
            _resolveDisplayString(display['label'], entity) ?? '';
        return Column(
          mainAxisAlignment: MainAxisAlignment.center,
          mainAxisSize: MainAxisSize.max,
          children: [
            Text(
              emojiGlyph,
              style: TextStyle(fontSize: cellSize * 0.48, height: 1.1),
            ),
            if (emojiLabel.isNotEmpty)
              Text(
                emojiLabel,
                style: TextStyle(
                  color: Colors.white,
                  fontWeight: FontWeight.bold,
                  fontSize: cellSize * 0.23,
                  height: 1.0,
                  shadows: const [Shadow(color: Colors.black87, blurRadius: 2)],
                ),
              ),
          ],
        );
      case 'icon':
        return Container(
          color: color,
          alignment: Alignment.center,
          child: Icon(
            _materialIcon(display['value'] as String?),
            size: cellSize * 0.65,
            color: Colors.white70,
          ),
        );
      default:
        return null;
    }
  }

  /// Resolves a `display.color` spec. Accepts `null`, a palette name
  /// (`"red"`), or one of the substitution tokens:
  ///   - `@param:<key>`        — stringify a param as a palette key
  ///   - `@hue:<source>`       — derive an HSL colour from a numeric
  ///                             string. `<source>` is itself a string spec
  ///                             (literal int, or a nested `@param:` /
  ///                             `@kind_suffix:` token).
  Color? _resolveDisplayColor(dynamic spec, EntityInstance entity) {
    if (spec is! String) return null;
    if (spec.startsWith('@hue:')) {
      final source = _resolveDisplayString(spec.substring(5), entity);
      final n = source == null ? null : int.tryParse(source);
      return n == null ? null : _numberColor(n);
    }
    if (spec.startsWith('@param:')) {
      final key = resolveDisplayMapKey(spec, entity);
      return key == null ? null : _namedColor(key);
    }
    return _namedColor(spec);
  }

  /// Resolves a string spec used inside `display` (label text, the source
  /// of `@hue:`, …). Tokens:
  ///   - `@param:<key>`         — entity.param(key).toString()
  ///   - `@kind_suffix:<prefix>` — entity.kind with [prefix] removed
  ///   - anything else           — literal
  String? _resolveDisplayString(dynamic spec, EntityInstance entity) {
    if (spec is! String) return null;
    if (spec.startsWith('@param:')) {
      final v = entity.param(spec.substring(7));
      return v?.toString();
    }
    if (spec.startsWith('@kind_suffix:')) {
      final prefix = spec.substring(13);
      return entity.kind.startsWith(prefix)
          ? entity.kind.substring(prefix.length)
          : null;
    }
    if (spec.startsWith('@variable:')) {
      final key = spec.substring(10);
      final v = state.variables[key];
      return v?.toString();
    }
    return spec;
  }

  /// Tiny lookup so a pack can name a Material icon by its standard name.
  /// Extend as needed; unknown names render the default placeholder.
  IconData _materialIcon(String? name) => switch (name) {
    'blur_on' => Icons.blur_on,
    'star' => Icons.star,
    'flag' => Icons.flag,
    _ => Icons.circle_outlined,
  };
}

class _EmitterArmPainter extends CustomPainter {
  final Color color;
  final List<Offset> vectors;

  const _EmitterArmPainter({required this.color, required this.vectors});

  @override
  void paint(Canvas canvas, Size size) {
    final center = size.center(Offset.zero);
    final shortestSide = min(size.width, size.height);
    final laneWidth = shortestSide * 0.16;
    final glowPaint = Paint()
      ..color = color.withValues(alpha: 0.16)
      ..strokeWidth = laneWidth * 1.35
      ..strokeCap = StrokeCap.round
      ..maskFilter = MaskFilter.blur(BlurStyle.normal, shortestSide * 0.045);
    final surfacePaint = Paint()
      ..color = Color.lerp(color, Colors.white, 0.6)!.withValues(alpha: 0.7)
      ..strokeWidth = laneWidth
      ..strokeCap = StrokeCap.round;
    final highlightPaint = Paint()
      ..color = Color.lerp(color, Colors.white, 0.86)!.withValues(alpha: 0.55)
      ..strokeWidth = laneWidth * 0.34
      ..strokeCap = StrokeCap.round;

    for (final vector in vectors) {
      final endpoint = Offset(
        center.dx + vector.dx * size.width * 0.38,
        center.dy + vector.dy * size.height * 0.38,
      );
      canvas.drawLine(center, endpoint, glowPaint);
      canvas.drawLine(center, endpoint, surfacePaint);
      canvas.drawLine(center, endpoint, highlightPaint);
    }
  }

  @override
  bool shouldRepaint(covariant _EmitterArmPainter oldDelegate) =>
      oldDelegate.color != color || !listEquals(oldDelegate.vectors, vectors);
}

class _RigidPivotPainter extends CustomPainter {
  final LevelState state;
  final GameDefinition game;
  final double cellSize;

  const _RigidPivotPainter(this.state, this.game, this.cellSize);

  @override
  void paint(Canvas canvas, Size size) {
    for (final sys in game.systems) {
      if (!sys.enabled || sys.type != 'rigid_pivot') continue;
      final actorLayerId = sys.config['actorLayer'] is String
          ? sys.config['actorLayer'] as String
          : 'actors';
      final anchorKind = sys.config['anchorKind'] is String
          ? sys.config['anchorKind'] as String
          : 'anchor';
      final tipKind = sys.config['tipKind'] is String
          ? sys.config['tipKind'] as String
          : 'tip';
      final loadedTipKind = sys.config['loadedTipKind'] is String
          ? sys.config['loadedTipKind'] as String
          : 'tip_loaded';
      final layer = state.board.layers[actorLayerId];
      if (layer != null) {
        Position? anchorPos;
        Position? tipPos;
        for (final entry in layer.entries()) {
          if (entry.value.kind == anchorKind && anchorPos == null) {
            anchorPos = entry.key;
          } else if ((entry.value.kind == tipKind ||
                  entry.value.kind == loadedTipKind) &&
              tipPos == null) {
            tipPos = entry.key;
          }
        }
        if (anchorPos != null && tipPos != null) {
          final pA = Offset(
            (anchorPos.x + 0.5) * cellSize,
            (anchorPos.y + 0.5) * cellSize,
          );
          final pF = Offset(
            (tipPos.x + 0.5) * cellSize,
            (tipPos.y + 0.5) * cellSize,
          );
          final vec = pF - pA;
          final dist = vec.distance;
          if (dist >= cellSize * 0.4) {
            final dir = vec / dist;
            final perp = Offset(-dir.dy, dir.dx);
            final start = pA + dir * (cellSize * 0.24);
            final end = pF - dir * (cellSize * 0.20);
            if ((end - start).distance > 0) {
              final halfW = max(3.5, cellSize * 0.085);
              final barPath = Path()
                ..moveTo(start.dx + perp.dx * halfW, start.dy + perp.dy * halfW)
                ..lineTo(end.dx + perp.dx * halfW, end.dy + perp.dy * halfW)
                ..lineTo(end.dx - perp.dx * halfW, end.dy - perp.dy * halfW)
                ..lineTo(start.dx - perp.dx * halfW, start.dy - perp.dy * halfW)
                ..close();
              canvas.drawPath(
                barPath.shift(Offset(0, max(1.5, cellSize * 0.03))),
                Paint()
                  ..color = const Color(0xFF000000).withValues(alpha: 0.45),
              );
              final gradPaint = Paint()
                ..shader =
                    LinearGradient(
                      begin: Alignment.topLeft,
                      end: Alignment.bottomRight,
                      colors: const [
                        Color(0xFFFEF3C7),
                        Color(0xFFD97706),
                        Color(0xFF78350F),
                      ],
                    ).createShader(
                      Rect.fromPoints(start + perp * halfW, end - perp * halfW),
                    );
              canvas.drawPath(barPath, gradPaint);
              canvas.drawPath(
                barPath,
                Paint()
                  ..color = const Color(0xFF1E293B)
                  ..style = PaintingStyle.stroke
                  ..strokeWidth = max(1.2, cellSize * 0.025),
              );
            }
          }
        }
      }

      // Draw connecting iron bars for any synced rotating gate arms
      final obsLayerId = sys.config['obstacleLayer'] is String
          ? sys.config['obstacleLayer'] as String
          : 'objects';
      final syncPostKind = sys.config['syncPostKind'] is String
          ? sys.config['syncPostKind'] as String
          : 'sync_post';
      final syncArmKind = sys.config['syncArmKind'] is String
          ? sys.config['syncArmKind'] as String
          : 'sync_arm';
      final revPostKind = sys.config['reversePostKind'] is String
          ? sys.config['reversePostKind'] as String
          : 'rev_post';
      final revArmKind = sys.config['reverseArmKind'] is String
          ? sys.config['reverseArmKind'] as String
          : 'rev_arm';
      final obsLayer = state.board.layers[obsLayerId];
      final closedKind =
          sys.config['keyGateClosedKind'] as String? ?? 'gate_closed';
      final openKind = sys.config['keyGateOpenKind'] as String? ?? 'gate_open';
      final socketKind = sys.config['keySocketKind'] as String? ?? 'key_socket';
      for (final boardLayer in state.board.layers.values) {
        for (final entry in boardLayer.entries()) {
          final entity = entry.value;
          if (entity.kind != closedKind &&
              entity.kind != openKind &&
              entity.kind != socketKind)
            continue;
          final center = Offset(
            (entry.key.x + .5) * cellSize,
            (entry.key.y + .5) * cellSize,
          );
          final active =
              entity.kind == openKind ||
              (entity.kind == socketKind &&
                  obsLayer?.getAt(entry.key)?.kind ==
                      (sys.config['coreKind'] ?? 'core'));
          if (entity.kind == socketKind) {
            for (final dx in [-.27, .27]) {
              for (final dy in [-.27, .27]) {
                final indicator = center + Offset(dx * cellSize, dy * cellSize);
                if (active) {
                  canvas.drawCircle(
                    indicator,
                    cellSize * .058,
                    Paint()
                      ..color = const Color(0xFF5EEAD4).withValues(alpha: .22),
                  );
                }
                canvas.drawCircle(
                  indicator,
                  cellSize * .031,
                  Paint()
                    ..color = active
                        ? const Color(0xFF5EEAD4)
                        : const Color(0xFF27272A),
                );
                canvas.drawCircle(
                  indicator - Offset(cellSize * .006, cellSize * .008),
                  cellSize * .010,
                  Paint()
                    ..color = active
                        ? const Color(0xFFCCFBF1)
                        : const Color(0xFF78716C),
                );
              }
            }
          }
          final id = entity.params['label']?.toString() ?? '';
          if (id.isEmpty) continue;
          bool sameGateAt(Position pos) {
            final neighbor = obsLayer?.getAt(pos);
            return neighbor != null &&
                (neighbor.kind == closedKind || neighbor.kind == openKind) &&
                neighbor.params['label']?.toString() == id;
          }

          if (entity.kind != socketKind &&
              (sameGateAt(Position(entry.key.x, entry.key.y - 1)) ||
                  sameGateAt(Position(entry.key.x - 1, entry.key.y)))) {
            continue;
          }
          final badge = center + Offset(cellSize * .29, -cellSize * .29);
          final plaque = RRect.fromRectAndRadius(
            Rect.fromCenter(
              center: badge,
              width: cellSize * .28,
              height: cellSize * .27,
            ),
            Radius.circular(cellSize * .035),
          );
          canvas.drawRRect(
            plaque.shift(Offset(0, cellSize * .025)),
            Paint()..color = const Color(0xFF000000).withValues(alpha: .45),
          );
          canvas.drawRRect(
            plaque,
            Paint()
              ..shader = const LinearGradient(
                begin: Alignment.topLeft,
                end: Alignment.bottomRight,
                colors: [
                  Color(0xFFE7D8BD),
                  Color(0xFFAB9270),
                  Color(0xFF75634D),
                ],
              ).createShader(plaque.outerRect),
          );
          canvas.drawRRect(
            plaque,
            Paint()
              ..color = active
                  ? const Color(0xFF5EEAD4)
                  : const Color(0xFF4A4035)
              ..style = PaintingStyle.stroke
              ..strokeWidth = max(1.0, cellSize * .018),
          );
          final label = TextPainter(
            text: TextSpan(
              text: id,
              style: TextStyle(
                color: const Color(0xFF29241F),
                fontSize: cellSize * .185,
                fontWeight: FontWeight.w800,
                shadows: [
                  Shadow(
                    color: const Color(0xFFF5EBDD),
                    offset: Offset(0, cellSize * .008),
                  ),
                ],
              ),
            ),
            textDirection: TextDirection.ltr,
          )..layout();
          label.paint(
            canvas,
            badge - Offset(label.width / 2, label.height / 2),
          );
        }
      }
      if (obsLayer != null) {
        void drawBars(String pKind, String aKind, List<Color> colors) {
          final posts = <Position>[];
          final arms = <Position>[];
          for (final e in obsLayer.entries()) {
            if (e.value.kind == pKind) posts.add(e.key);
            if (e.value.kind == aKind) arms.add(e.key);
          }
          for (final ap in arms) {
            for (final pp in posts) {
              if ((ap.x - pp.x).abs() + (ap.y - pp.y).abs() == 1) {
                final sA = Offset(
                  (pp.x + 0.5) * cellSize,
                  (pp.y + 0.5) * cellSize,
                );
                final sB = Offset(
                  (ap.x + 0.5) * cellSize,
                  (ap.y + 0.5) * cellSize,
                );
                final sv = sB - sA;
                final sd = sv / sv.distance;
                final sperp = Offset(-sd.dy, sd.dx);
                final st = sA + sd * (cellSize * 0.22);
                final en = sB - sd * (cellSize * 0.20);
                final hw = max(3.0, cellSize * 0.075);
                final sp = Path()
                  ..moveTo(st.dx + sperp.dx * hw, st.dy + sperp.dy * hw)
                  ..lineTo(en.dx + sperp.dx * hw, en.dy + sperp.dy * hw)
                  ..lineTo(en.dx - sperp.dx * hw, en.dy - sperp.dy * hw)
                  ..lineTo(st.dx - sperp.dx * hw, st.dy - sperp.dy * hw)
                  ..close();
                canvas.drawPath(
                  sp.shift(Offset(0, max(1.5, cellSize * 0.03))),
                  Paint()
                    ..color = const Color(0xFF000000).withValues(alpha: 0.4),
                );
                canvas.drawPath(
                  sp,
                  Paint()
                    ..shader =
                        LinearGradient(
                          begin: Alignment.topLeft,
                          end: Alignment.bottomRight,
                          colors: colors,
                        ).createShader(
                          Rect.fromPoints(st + sperp * hw, en - sperp * hw),
                        ),
                );
                canvas.drawPath(
                  sp,
                  Paint()
                    ..color = const Color(0xFF0F172A)
                    ..style = PaintingStyle.stroke
                    ..strokeWidth = max(1.0, cellSize * 0.022),
                );
                break;
              }
            }
          }
          for (final pp in posts) {
            final badge = Offset(
              (pp.x + 0.80) * cellSize,
              (pp.y + 0.20) * cellSize,
            );
            canvas.drawCircle(
              badge,
              cellSize * 0.14,
              Paint()..color = const Color(0xFF1E293B),
            );
            final label = TextPainter(
              text: TextSpan(
                text: pKind == revPostKind ? '↺' : '↻',
                style: TextStyle(
                  color: const Color(0xFFFEF3C7),
                  fontSize: cellSize * 0.23,
                  fontWeight: FontWeight.bold,
                ),
              ),
              textDirection: TextDirection.ltr,
            )..layout();
            label.paint(
              canvas,
              badge - Offset(label.width / 2, label.height / 2),
            );
          }
        }

        drawBars(syncPostKind, syncArmKind, const [
          Color(0xFFCBD5E1),
          Color(0xFF64748B),
          Color(0xFF334155),
        ]);
        drawBars(revPostKind, revArmKind, const [
          Color(0xFFCBD5E1),
          Color(0xFF64748B),
          Color(0xFF334155),
        ]);
      }
    }
  }

  @override
  bool shouldRepaint(covariant _RigidPivotPainter oldDelegate) =>
      oldDelegate.state != state || oldDelegate.cellSize != cellSize;
}

class _DisplayLinkPainter extends CustomPainter {
  final List<_DisplayLink> links;
  final double cellSize;
  final Color color;

  const _DisplayLinkPainter(this.links, this.cellSize, this.color);

  @override
  void paint(Canvas canvas, Size size) {
    for (final link in links) {
      final source = Offset(
        (link.source.x + 0.5) * cellSize,
        (link.source.y + 0.5) * cellSize,
      );
      final target = Offset(
        (link.target.x + 0.5) * cellSize,
        (link.target.y + 0.5) * cellSize,
      );
      final vector = target - source;
      final distance = vector.distance;
      if (distance < cellSize * 0.55) continue;
      final direction = vector / distance;
      final start = source + direction * cellSize * 0.31;
      final end = target - direction * cellSize * 0.31;
      final ink = color.withValues(alpha: link.used ? 0.25 : 0.8);
      final paint = Paint()
        ..color = ink
        ..strokeWidth = max(2, cellSize * 0.045)
        ..strokeCap = StrokeCap.round;
      canvas.drawLine(start, end, paint);
      final side = Offset(-direction.dy, direction.dx);
      final arrow = Path()
        ..moveTo(end.dx, end.dy)
        ..lineTo(
          end.dx - direction.dx * cellSize * 0.09 + side.dx * cellSize * 0.065,
          end.dy - direction.dy * cellSize * 0.09 + side.dy * cellSize * 0.065,
        )
        ..lineTo(
          end.dx - direction.dx * cellSize * 0.09 - side.dx * cellSize * 0.065,
          end.dy - direction.dy * cellSize * 0.09 - side.dy * cellSize * 0.065,
        )
        ..close();
      canvas.drawPath(arrow, Paint()..color = ink);
    }
  }

  @override
  bool shouldRepaint(covariant _DisplayLinkPainter oldDelegate) =>
      oldDelegate.cellSize != cellSize ||
      oldDelegate.color != color ||
      !listEquals(oldDelegate.links, links);
}

class _CascadeTransferPainter extends CustomPainter {
  final List<CascadeTransferFeedback> transfers;
  final double cellSize;
  final double progress;
  final Color color;

  const _CascadeTransferPainter(
    this.transfers,
    this.cellSize,
    this.progress,
    this.color,
  );

  @override
  void paint(Canvas canvas, Size size) {
    final eased = Curves.easeInOut.transform(progress);
    final pathPaint = Paint()
      ..color = color.withValues(alpha: 0.22)
      ..strokeWidth = max(2.0, cellSize * 0.065)
      ..strokeCap = StrokeCap.round;
    final trailPaint = Paint()
      ..color = color.withValues(alpha: 0.68)
      ..strokeWidth = max(3.0, cellSize * 0.11)
      ..strokeCap = StrokeCap.round
      ..maskFilter = MaskFilter.blur(BlurStyle.normal, cellSize * 0.055);
    final pulsePaint = Paint()
      ..color = Color.lerp(color, Colors.white, 0.58)!
      ..maskFilter = MaskFilter.blur(BlurStyle.normal, cellSize * 0.035);

    for (final transfer in transfers) {
      final start = Offset(
        (transfer.source.x + 0.5) * cellSize,
        (transfer.source.y + 0.5) * cellSize,
      );
      final end = Offset(
        (transfer.destination.x + 0.5) * cellSize,
        (transfer.destination.y + 0.5) * cellSize,
      );
      final pulse = Offset.lerp(start, end, eased)!;
      final trailStart = Offset.lerp(start, end, max(0.0, eased - 0.22))!;
      canvas.drawLine(start, end, pathPaint);
      canvas.drawLine(trailStart, pulse, trailPaint);
      canvas.drawCircle(pulse, max(4.0, cellSize * 0.085), pulsePaint);
    }
  }

  @override
  bool shouldRepaint(covariant _CascadeTransferPainter oldDelegate) =>
      oldDelegate.progress != progress ||
      oldDelegate.cellSize != cellSize ||
      oldDelegate.color != color ||
      !listEquals(oldDelegate.transfers, transfers);
}

// ---------------------------------------------------------------------------
// Target board renderer (for board_match goal display)
// ---------------------------------------------------------------------------

/// Renders a static mini-grid from a board_match goal's targetLayers config.
/// targetLayers maps layer id → 2D list [y][x] of kind strings (nullable).
/// Pass [currentState] to highlight cells that already match the target.
class TargetBoardRenderer extends StatelessWidget {
  final Map<String, dynamic> targetLayers;
  final List<String> matchParams;
  final LevelState? currentState;

  /// Pack-specific colour overrides forwarded to [cellNamedColor]. Pass
  /// `packService.theme?.palette` from the caller; null falls back to
  /// the renderer's built-in palette.
  final Map<String, String>? palette;

  // This is a compact goal reference, not the main play surface, so its cell
  // size is capped independently of the real board's dimensions. Without a
  // budget a large board (e.g. 25x13) renders at full _maxCellSize and this
  // "banner" grows to rival the main board itself, starving it of the screen
  // space _buildGoalGuidePanel's parent Column never reserves for it.
  //
  // No LayoutBuilder here: _buildGoalGuidePanel wraps this in IntrinsicHeight
  // to line it up with the guide panel beside it, and IntrinsicHeight queries
  // its children's intrinsic dimensions during layout. LayoutBuilder's render
  // object does not support that query and throws, which took down every
  // level with a board_match goal, not just the ones with large boards.
  static const double _maxCellSize = 24.0;
  static const double _minCellSize = 6.0;
  static const double _maxBannerHeight = 96.0;
  static const double _maxBannerWidth = 200.0;

  const TargetBoardRenderer({
    super.key,
    required this.targetLayers,
    this.matchParams = const [],
    this.currentState,
    this.palette,
  });

  @override
  Widget build(BuildContext context) {
    final firstLayer = targetLayers.values.firstOrNull;
    if (firstLayer == null) return const SizedBox.shrink();
    final rows = (firstLayer as List).length;
    final cols = rows > 0 ? (firstLayer[0] as List).length : 0;
    if (rows == 0 || cols == 0) return const SizedBox.shrink();

    double cellSize = _maxCellSize;
    cellSize = min(cellSize, _maxBannerHeight / rows);
    cellSize = min(cellSize, _maxBannerWidth / cols);
    cellSize = max(cellSize, _minCellSize);

    return SizedBox(
      width: cellSize * cols,
      height: cellSize * rows,
      child: Stack(
        children: [
          for (int y = 0; y < rows; y++)
            for (int x = 0; x < cols; x++)
              Positioned(
                left: x * cellSize,
                top: y * cellSize,
                width: cellSize,
                height: cellSize,
                child: _TargetCell(
                  x: x,
                  y: y,
                  targetLayers: targetLayers,
                  matchParams: matchParams,
                  currentState: currentState,
                  palette: palette,
                  cellSize: cellSize,
                ),
              ),
        ],
      ),
    );
  }
}

class _TargetCell extends StatelessWidget {
  final int x, y;
  final Map<String, dynamic> targetLayers;
  final List<String> matchParams;
  final LevelState? currentState;
  final Map<String, String>? palette;
  final double cellSize;

  const _TargetCell({
    required this.x,
    required this.y,
    required this.targetLayers,
    required this.matchParams,
    required this.cellSize,
    this.currentState,
    this.palette,
  });

  Map<String, dynamic>? _targetAt(String layerId) {
    final layer = targetLayers[layerId] as List?;
    if (layer == null || y >= layer.length) return null;
    final row = layer[y] as List?;
    if (row == null || x >= row.length) return null;
    final cell = row[x];
    // A target cell is either a bare kind or the full entry form the spec's own
    // example uses, `{"kind": "...", "<param>": ...}`. Casting straight to
    // String threw on the second one and took the whole goal panel down.
    if (cell is String) return {'kind': cell};
    if (cell is Map && cell['kind'] is String) {
      return Map<String, dynamic>.from(cell);
    }
    return null;
  }

  bool _matches(Map<String, dynamic> target, String layerId) {
    final cs = currentState;
    if (cs == null) return false;
    final entity = cs.board.getEntity(layerId, Position(x, y));
    if (entity?.kind != target['kind']) return false;
    for (final name in matchParams) {
      if (!target.containsKey(name) || entity?.param(name) != target[name]) {
        return false;
      }
    }
    return true;
  }

  @override
  Widget build(BuildContext context) {
    String? kind;
    Map<String, dynamic>? target;
    bool matched = false;
    // Read whichever layers the goal actually declares — a pack may target
    // `ground` (terrain-shaping goals) just as well as `objects`.
    for (final layerId in targetLayers.keys) {
      final candidate = _targetAt(layerId);
      if (candidate != null) {
        target = candidate;
        kind = candidate['kind'] as String;
        matched = _matches(candidate, layerId);
        break;
      }
    }
    final bgColor = matched
        ? Colors.lightGreen.shade200
        : const Color(0xFFF5F0E8);
    return Container(
      decoration: BoxDecoration(
        color: bgColor,
        border: const Border.fromBorderSide(
          BorderSide(color: Colors.black12, width: 0.5),
        ),
      ),
      child: kind != null ? _buildTargetCell(kind, target!) : null,
    );
  }

  Widget _buildTargetCell(String kind, Map<String, dynamic> target) {
    final color = _cellColor(kind);
    String? label;
    if (matchParams.length == 1 && target.containsKey(matchParams.single)) {
      label = target[matchParams.single]?.toString();
    } else if (kind.startsWith('num_')) {
      label = kind.substring(4);
    }
    return Container(
      margin: EdgeInsets.all(cellSize * 0.1),
      decoration: BoxDecoration(
        color: color,
        borderRadius: BorderRadius.circular(cellSize * 0.1),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withOpacity(0.2),
            blurRadius: 2,
            offset: const Offset(1, 1),
          ),
        ],
      ),
      child: label != null
          ? Center(
              child: Text(
                label,
                style: TextStyle(
                  fontSize: cellSize * 0.42,
                  fontWeight: FontWeight.bold,
                  color: Colors.white,
                ),
              ),
            )
          : null,
    );
  }

  Color _cellColor(String kind) {
    if (kind.startsWith('cell_')) return _namedColor(kind.substring(5));
    // A pack may colour a goal swatch by naming the entity kind in its palette.
    final fromPalette = palette?[kind];
    if (fromPalette != null) {
      final parsed = _parsePaletteHex(fromPalette);
      if (parsed != null) return parsed;
    }
    return switch (kind) {
      'empty' => const Color(0xFFF5F0E8),
      'rock' => const Color(0xFF9E9E9E),
      'wood' => const Color(0xFFFF9800),
      _ => const Color(0xFFF8BBD9),
    };
  }

  Color _namedColor(String name) => cellNamedColor(name, palette: palette);
}

// ---------------------------------------------------------------------------
// Pipe tile painter
// ---------------------------------------------------------------------------

class _PipeCellPainter extends CustomPainter {
  final bool openLeft, openRight, openUp, openDown, isExit;

  const _PipeCellPainter({
    required this.openLeft,
    required this.openRight,
    required this.openUp,
    required this.openDown,
    required this.isExit,
  });

  static const _bg = Color(0xFF37474F); // dark steel background
  static const _wall = Color(0xFF263238); // darker outline
  static const _lumen = Color(0xFF78909C); // inner channel fill
  static const _lumenLight = Color(0xFF90A4AE); // highlight inside channel

  @override
  void paint(Canvas canvas, Size size) {
    final w = size.width;
    final h = size.height;
    final r = min(w, h);
    final cr = r * 0.30; // channel half-width (30% of cell)

    // Fill background.
    canvas.drawRect(Rect.fromLTWH(0, 0, w, h), Paint()..color = _bg);

    final lumenPaint = Paint()..color = _lumen;
    final lightPaint = Paint()..color = _lumenLight;
    final wallPaint = Paint()
      ..color = _wall
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.0;

    final cx = w / 2;
    final cy = h / 2;

    // Draw channel segments for each open direction.
    // Each segment is a filled rectangle from cell center toward the open edge.
    void drawSegment(double x1, double y1, double x2, double y2) {
      final rect = Rect.fromPoints(Offset(x1, y1), Offset(x2, y2));
      canvas.drawRect(rect, lumenPaint);
      // Small highlight strip along the top/left edge of each channel.
      final isHoriz = (y2 - y1).abs() < (x2 - x1).abs();
      if (isHoriz) {
        canvas.drawRect(
          Rect.fromLTWH(rect.left, rect.top, rect.width, rect.height * 0.25),
          lightPaint,
        );
      } else {
        canvas.drawRect(
          Rect.fromLTWH(rect.left, rect.top, rect.width * 0.25, rect.height),
          lightPaint,
        );
      }
      canvas.drawRect(rect, wallPaint);
    }

    // Center square — filled whenever two or more sides are open.
    final centerRect = Rect.fromLTWH(cx - cr, cy - cr, cr * 2, cr * 2);
    final openCount = [
      openLeft,
      openRight,
      openUp,
      openDown,
    ].where((v) => v).length;
    if (openCount >= 2) {
      canvas.drawRect(centerRect, lumenPaint);
      canvas.drawRect(centerRect, wallPaint);
    }

    if (openLeft) drawSegment(0, cy - cr, cx, cy + cr);
    if (openRight) drawSegment(cx, cy - cr, w, cy + cr);
    if (openUp) drawSegment(cx - cr, 0, cx + cr, cy);
    if (openDown) drawSegment(cx - cr, cy, cx + cr, h);

    // Exit indicator: small downward chevron at the bottom edge.
    if (isExit) {
      final chevronPaint = Paint()
        ..color = Colors.white54
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1.5
        ..strokeCap = StrokeCap.round;
      final bx = cx;
      final by = h - r * 0.1;
      final arm = r * 0.12;
      canvas.drawLine(Offset(bx - arm, by - arm), Offset(bx, by), chevronPaint);
      canvas.drawLine(Offset(bx, by), Offset(bx + arm, by - arm), chevronPaint);
    }
  }

  @override
  bool shouldRepaint(_PipeCellPainter old) =>
      old.openLeft != openLeft ||
      old.openRight != openRight ||
      old.openUp != openUp ||
      old.openDown != openDown ||
      old.isExit != isExit;
}

// ---------------------------------------------------------------------------

/// Strokes the outer perimeter of every contiguous region of cells whose
/// kind has `outline` set in game.json. For each cell in such a region we
/// draw an edge segment on the sides whose neighbour is NOT in the region;
/// stitched together this traces the region boundary exactly once. Layer is
/// taken from the kind def, so the same outline kind in a different layer
/// works without configuration.
class _OutlinePainter extends CustomPainter {
  final LevelState state;
  final GameDefinition game;
  final double cellSize;

  const _OutlinePainter(this.state, this.game, this.cellSize);

  @override
  void paint(Canvas canvas, Size size) {
    for (final entry in game.entityKinds.entries) {
      final kindId = entry.key;
      final kindDef = entry.value;
      final outline = kindDef.outline;
      if (outline == null) continue;

      final color =
          _parseHex(outline['color'] as String?) ?? const Color(0xFF222222);
      final width = (outline['width'] as num?)?.toDouble() ?? 2.0;
      final paint = Paint()
        ..color = color
        ..strokeWidth = width
        ..style = PaintingStyle.stroke
        ..strokeCap = StrokeCap.square;

      final layer = state.board.layers[kindDef.layer];
      if (layer == null) continue;

      bool inSet(int x, int y) {
        if (x < 0 || y < 0) return false;
        final e = layer.getAt(Position(x, y));
        return e != null && e.kind == kindId;
      }

      for (final cell in layer.entries()) {
        if (cell.value.kind != kindId) continue;
        final px = cell.key.x * cellSize;
        final py = cell.key.y * cellSize;
        final left = px;
        final top = py;
        final right = px + cellSize;
        final bottom = py + cellSize;

        if (!inSet(cell.key.x, cell.key.y - 1)) {
          canvas.drawLine(Offset(left, top), Offset(right, top), paint);
        }
        if (!inSet(cell.key.x + 1, cell.key.y)) {
          canvas.drawLine(Offset(right, top), Offset(right, bottom), paint);
        }
        if (!inSet(cell.key.x, cell.key.y + 1)) {
          canvas.drawLine(Offset(left, bottom), Offset(right, bottom), paint);
        }
        if (!inSet(cell.key.x - 1, cell.key.y)) {
          canvas.drawLine(Offset(left, top), Offset(left, bottom), paint);
        }
      }
    }
  }

  Color? _parseHex(String? hex) {
    if (hex == null) return null;
    var s = hex.trim();
    if (s.startsWith('#')) s = s.substring(1);
    if (s.length == 6) s = 'FF$s';
    if (s.length != 8) return null;
    final v = int.tryParse(s, radix: 16);
    return v == null ? null : Color(v);
  }

  @override
  bool shouldRepaint(_OutlinePainter old) =>
      !identical(old.state, state) || old.cellSize != cellSize;
}
