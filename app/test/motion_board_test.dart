import 'package:flutter_test/flutter_test.dart';
import 'package:gridponder_app/src/animation/motion_board.dart';
import 'package:gridponder_engine/engine.dart';

const _layerDefs = [
  LayerDef(id: 'ground', occupancy: 'exactly_one', defaultKind: 'brush'),
  LayerDef(id: 'actors', occupancy: 'zero_or_one'),
];

/// A 4x1 strip: the avatar at [avatarX], one Cinder at [actorX], and [burnt]
/// cells turned to ember.
LevelState _state({
  required int avatarX,
  required int actorX,
  Set<int> burnt = const {},
}) {
  final board = Board.fromJson({
    'size': [4, 1],
    'layers': {
      'ground': [
        [for (var x = 0; x < 4; x++) burnt.contains(x) ? 'ember' : 'brush'],
      ],
      'actors': {
        'format': 'sparse',
        'entries': [
          {
            'position': [actorX, 0],
            'kind': 'cinder',
          },
        ],
      },
    },
  }, _layerDefs);

  return LevelState(
    board: board,
    avatar: AvatarState(enabled: true, position: Position(avatarX, 0)),
    variables: {},
  );
}

TravellingEntity _cinder(int fromX, int toX) => TravellingEntity(
  from: Position(fromX, 0),
  to: Position(toX, 0),
  layer: 'actors',
  entity: const EntityInstance('cinder'),
);

String? _actorAt(LevelState s, int x) =>
    s.board.getEntity('actors', Position(x, 0))?.kind;

String? _groundAt(LevelState s, int x) =>
    s.board.getEntity('ground', Position(x, 0))?.kind;

void main() {
  test('parses an optional ordered mover preview', () {
    final ui = GameUiConfig.fromJson({
      'moverSequencePreview': {
        'stepTagPrefix': 'item_',
        'colorParam': 'tint',
        'progressVariable': 'completed',
      },
    });
    expect(ui.moverSequencePreview?.stepTagPrefix, 'item_');
    expect(ui.moverSequencePreview?.colorParam, 'tint');
    expect(ui.moverSequencePreview?.progressVariable, 'completed');
    expect(GameUiConfig.fromJson({}).moverSequencePreview, isNull);
  });
  test('theme parses individual effect frames and loss image', () {
    final theme = ThemeDef.fromJson({
      'effects': {
        'impact': {
          'framePaths': ['a.png', 'b.png'],
          'lossImage': 'end.png',
        },
      },
    });
    final effect = theme.effects['impact']!.single;
    expect(effect.frames, 2);
    expect(effect.framePaths, ['a.png', 'b.png']);
    expect(effect.lossImage, 'end.png');
  });
  test('linked body and opted-in actors animate with avatar', () {
    final game = GameDefinition.fromJson({
      'entityKinds': {
        'part': {'layer': 'tail', 'symbol': 'p'},
        'actor': {'layer': 'actors', 'symbol': 'a'},
      },
      'systems': [
        {
          'id': 'chain',
          'type': 'trailing_body',
          'config': {'bodyLayer': 'tail'},
        },
      ],
    }, id: 'motion_test');
    final a = AnimationStep.entityMove(
      const Position(0, 0),
      const Position(1, 0),
      'part',
      'tail',
      stage: 1,
    );
    final b = AnimationStep.entityMove(
      const Position(1, 0),
      const Position(2, 0),
      'part',
      'tail',
      stage: 1,
    );
    final c = AnimationStep.entityMove(
      const Position(3, 0),
      const Position(4, 0),
      'actor',
      'actors',
      stage: 3,
    );
    final travellers = {
      a: const TravellingEntity(
        from: Position(0, 0),
        to: Position(1, 0),
        layer: 'tail',
        entity: EntityInstance('part'),
      ),
      b: const TravellingEntity(
        from: Position(1, 0),
        to: Position(2, 0),
        layer: 'tail',
        entity: EntityInstance('part'),
      ),
      c: const TravellingEntity(
        from: Position(3, 0),
        to: Position(4, 0),
        layer: 'actors',
        entity: EntityInstance('actor'),
      ),
    };
    expect(avatarConcurrentMoves([a, b, c], travellers, game), [a, b]);
    expect(
      avatarConcurrentMoves(
        [a, b, c],
        travellers,
        game,
        actorsWithAvatar: true,
      ),
      [a, b, c],
    );
    expect(
      ThemeDef.fromJson({'npcsAnimateWithAvatar': true}).npcsAnimateWithAvatar,
      isTrue,
    );
  });
  test('avatar concurrency preserves stage and shared-cell dependencies', () {
    final game = GameDefinition.fromJson({
      'entityKinds': {
        'cinder': {
          'layer': 'actors',
          'symbol': 'c',
          'display': {'moveWithAvatar': true},
        },
      },
    }, id: 'motion_test');
    AnimationStep step(int from, int to, int stage) => AnimationStep.entityMove(
      Position(from, 0),
      Position(to, 0),
      'cinder',
      'actors',
      stage: stage,
    );
    final first = step(0, 1, 2);
    final linked = step(1, 2, 3);
    final independent = step(3, 4, 2);
    final later = step(5, 6, 3);
    final travellers = {
      first: _cinder(0, 1),
      linked: _cinder(1, 2),
      independent: _cinder(3, 4),
      later: _cinder(5, 6),
    };
    expect(
      avatarConcurrentMoves(
        [first, independent, linked, later],
        travellers,
        game,
      ),
      [independent],
    );
  });

  group('boardDuringMotion', () {
    test('does not rewind the avatar while a later mover is in flight', () {
      final post = _state(avatarX: 1, actorX: 3, burnt: {2, 3});
      final shown = boardDuringMotion(post, inFlight: [_cinder(2, 3)]);

      expect(
        shown.avatar.position,
        const Position(1, 0),
        reason: 'the avatar has already walked; it must not hop back',
      );
    });

    test('does not rewind terrain while a later mover is in flight', () {
      final post = _state(avatarX: 1, actorX: 3, burnt: {2, 3});
      final shown = boardDuringMotion(post, inFlight: [_cinder(2, 3)]);

      expect(_groundAt(shown, 2), 'ember');
      expect(
        _groundAt(shown, 3),
        'ember',
        reason: 'fire that has already spread must not un-burn',
      );
    });

    test('lifts an in-flight mover off the board entirely', () {
      final post = _state(avatarX: 1, actorX: 3);
      final shown = boardDuringMotion(post, inFlight: [_cinder(2, 3)]);

      expect(
        _actorAt(shown, 3),
        isNull,
        reason: 'the sprite in flight is the only copy that should render',
      );
      expect(_actorAt(shown, 2), isNull);
    });

    // The other half of the same bug: before its stage ran, a mover was drawn
    // at its destination, so it teleported there during the avatar's step and
    // then snapped back to slide the distance a second time.
    test('holds a pending mover at its origin until its stage runs', () {
      final post = _state(avatarX: 1, actorX: 3);
      final shown = boardDuringMotion(post, pending: [_cinder(2, 3)]);

      expect(
        _actorAt(shown, 2),
        'cinder',
        reason: 'it has not moved yet, so it belongs on its origin',
      );
      expect(_actorAt(shown, 3), isNull);
    });

    test('with nothing travelling it is the finished board', () {
      final post = _state(avatarX: 1, actorX: 3, burnt: {2, 3});
      final shown = boardDuringMotion(post);

      expect(shown.avatar.position, const Position(1, 0));
      expect(_actorAt(shown, 3), 'cinder');
      expect(_groundAt(shown, 2), 'ember');
    });

    test('one mover into the cell another is leaving resolves both', () {
      // A moved 0->1 while B moved 1->2, so in the finished board they sit on
      // 1 and 2. Clearing destinations before placing origins is what keeps
      // this from depending on which one is handled first.
      final post = _state(avatarX: 3, actorX: 1);
      post.board.setEntity(
        'actors',
        const Position(2, 0),
        const EntityInstance('cinder'),
      );

      final shown = boardDuringMotion(
        post,
        pending: [_cinder(1, 2), _cinder(0, 1)],
      );

      expect(_actorAt(shown, 0), 'cinder', reason: 'A is still at its origin');
      expect(_actorAt(shown, 1), 'cinder', reason: 'B is still at its origin');
      expect(_actorAt(shown, 2), isNull, reason: 'nobody has arrived yet');
    });

    test('leaves the source state untouched', () {
      final post = _state(avatarX: 1, actorX: 3);
      boardDuringMotion(post, inFlight: [_cinder(2, 3)]);

      expect(
        _actorAt(post, 3),
        'cinder',
        reason: 'callers keep the engine state; it must not be mutated',
      );
    });

    // A path mover that exits the board leaves nothing at its destination, so
    // whatever the finished board holds there is not the mover's to clear.
    test('never clears the destination of a mover that left the board', () {
      final post = _state(avatarX: 0, actorX: 3);
      final exiting = TravellingEntity(
        from: const Position(1, 0),
        to: const Position(3, 0),
        layer: 'actors',
        entity: const EntityInstance('cinder'),
        removedAtEnd: true,
      );

      final pending = boardDuringMotion(post, pending: [exiting]);
      expect(_actorAt(pending, 1), 'cinder', reason: 'held at its origin');
      expect(_actorAt(pending, 3), 'cinder', reason: 'not the mover');

      final inFlight = boardDuringMotion(post, inFlight: [exiting]);
      expect(_actorAt(inFlight, 3), 'cinder', reason: 'not the mover');
    });

    test('lifts a path that ends where it began while it is in flight', () {
      final post = _state(avatarX: 0, actorX: 2);
      final shown = boardDuringMotion(post, inFlight: [_cinder(2, 2)]);

      expect(_actorAt(shown, 2), isNull);
    });
  });

  // A signal that switches after a flow has passed it must not switch before
  // the flow is seen to pass. Everything the turn did before the flow stays.
  group('transforms hidden behind a path', () {
    final events = [
      GameEvent.cellTransformed(
        const Position(0, 0),
        'brush',
        'ember',
        'ground',
      ),
      GameEvent.entityPathMoved(
        const [Position(2, 0), Position(3, 0)],
        'cinder',
        layer: 'actors',
      ),
      GameEvent.cellTransformed(
        const Position(1, 0),
        'brush',
        'ember',
        'ground',
      ),
    ];

    test('only the transforms after the first path are held back', () {
      final hidden = transformsAfterFirstPath(events);

      expect(hidden, hasLength(1));
      expect(hidden.single.position, const Position(1, 0));
    });

    test('are undone on the held board, keeping the cell params', () {
      final post = _state(avatarX: 3, actorX: 3, burnt: {0, 1});
      post.board.setEntity(
        'ground',
        const Position(1, 0),
        const EntityInstance('ember', {'variant': 'left'}),
      );

      final shown = boardDuringMotion(
        post,
        inFlight: [_cinder(2, 3)],
        hiddenTransforms: transformsAfterFirstPath(events),
      );

      expect(_groundAt(shown, 0), 'ember', reason: 'burnt before the path');
      expect(_groundAt(shown, 1), 'brush', reason: 'burns after the path');
      expect(
        shown.board.getEntity('ground', const Position(1, 0))!.param('variant'),
        'left',
      );
      expect(
        shown.avatar.position,
        const Position(3, 0),
        reason: 'the avatar is not rewound to replay a path',
      );
    });

    test('leave a cell that was rewritten since alone', () {
      final post = _state(avatarX: 3, actorX: 3);
      post.board.setEntity(
        'ground',
        const Position(1, 0),
        const EntityInstance('ash'),
      );

      final shown = boardDuringMotion(
        post,
        hiddenTransforms: transformsAfterFirstPath(events),
      );

      expect(_groundAt(shown, 1), 'ash');
    });
  });
}
