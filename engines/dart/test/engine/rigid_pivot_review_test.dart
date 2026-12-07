import 'package:gridponder_engine/engine.dart';
import 'package:test/test.dart';

void main() {
  test('equal nested entity parameters have the same hash', () {
    const first = EntityInstance('tip_loaded', {
      '__rigid_pivot_cargo_params': {'label': 'tag', 'values': [1, 2]},
    });
    const reordered = EntityInstance('tip_loaded', {
      '__rigid_pivot_cargo_params': {'values': [1, 2], 'label': 'tag'},
    });
    expect(first, reordered);
    expect(first.hashCode, reordered.hashCode);
    expect({first}.contains(reordered), isTrue);
  });

  test('sweep hazards work with and without an obstacle layer', () {
    for (final hasObjects in [true, false]) {
      final game = GameDefinition.fromJson({
        'layers': [
          {'id': 'ground', 'occupancy': 'exactly_one', 'default': 'floor'},
          {'id': 'actors', 'occupancy': 'zero_or_one'},
          if (hasObjects) {'id': 'objects', 'occupancy': 'zero_or_one'},
        ],
        'entityKinds': {
          'floor': {'layer': 'ground', 'symbol': '.'},
          'chasm': {'layer': 'ground', 'symbol': '~', 'tags': ['chasm']},
          'anchor': {'layer': 'actors', 'symbol': 'A'},
          'tip': {'layer': 'actors', 'symbol': 'T'},
        },
        'actions': [
          {'id': 'pivot_cw'}
        ],
        'systems': [
          {
            'id': 'pivot',
            'type': 'rigid_pivot',
            'config': {
              'sweepHazardTags': ['chasm'],
              'sweepHazardVariable': 'contact',
            },
          },
        ],
      });
      final level = LevelDefinition.fromJson({
        'id': 'sweep',
        'board': {
          'size': [3, 3],
          'layers': {
            'ground': {
              'format': 'sparse',
              'entries': [
                {'position': [2, 2], 'kind': 'chasm'},
              ],
            },
            'actors': {
              'format': 'sparse',
              'entries': [
                {'position': [1, 1], 'kind': 'anchor'},
                {'position': [2, 1], 'kind': 'tip'},
              ],
            },
          },
        },
        'goals': [],
      }, game.layers);
      final engine = TurnEngine(game, level);

      expect(engine.executeTurn(const GameAction('pivot_cw')).accepted, isTrue);
      expect(engine.state.variables['contact'], 1);
      expect(engine.state.board.getEntity('actors', const Position(2, 1))?.kind,
          'tip');
    }
  });
}
