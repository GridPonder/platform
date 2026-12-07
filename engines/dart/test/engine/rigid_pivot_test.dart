import 'package:gridponder_engine/engine.dart';
import 'package:test/test.dart';

GameDefinition _makeGame({List<int>? keyGate}) {
  return GameDefinition.fromJson({
    'layers': [
      {'id': 'ground', 'occupancy': 'exactly_one', 'default': 'floor'},
      {'id': 'objects', 'occupancy': 'zero_or_one'},
      {'id': 'actors', 'occupancy': 'zero_or_one'},
    ],
    'entityKinds': {
      'floor': {
        'layer': 'ground',
        'tags': ['walkable'],
        'symbol': '.'
      },
      'chasm': {
        'layer': 'ground',
        'tags': ['chasm'],
        'symbol': '~'
      },
      'bridge': {
        'layer': 'ground',
        'tags': ['walkable'],
        'symbol': '='
      },
      'pad': {
        'layer': 'ground',
        'tags': ['walkable', 'length_pad'],
        'symbol': 'G'
      },
      'wall': {
        'layer': 'objects',
        'tags': ['solid'],
        'symbol': '#'
      },
      'crate': {
        'layer': 'objects',
        'tags': ['pushable'],
        'symbol': 'C'
      },
      'anchor': {
        'layer': 'actors',
        'tags': ['actor'],
        'symbol': 'A'
      },
      'tip': {
        'layer': 'actors',
        'tags': ['actor'],
        'symbol': 'F'
      },
      'core': {'layer': 'objects', 'tags': [], 'symbol': 'k'},
      'tip_loaded': {
        'layer': 'actors',
        'tags': ['actor'],
        'symbol': 'L'
      },
      'gate_closed': {
        'layer': 'objects',
        'tags': ['solid'],
        'symbol': 'D'
      },
      'gate_open': {'layer': 'objects', 'tags': [], 'symbol': 'd'},
    },
    'actions': [
      {'id': 'pivot_cw', 'label': 'CW'},
      {'id': 'pivot_ccw', 'label': 'CCW'},
      {'id': 'swap_ends', 'label': 'Swap'},
      {'id': 'toggle_length', 'label': 'Len'},
      {'id': 'grab_drop', 'label': 'Carry'},
    ],
    'systems': [
      {
        'id': 'rp',
        'type': 'rigid_pivot',
        'config': {
          'actorLayer': 'actors',
          'anchorKind': 'anchor',
          'tipKind': 'tip',
          'obstacleLayer': 'objects',
          'groundLayer': 'ground',
          'blockedByTags': ['solid'],
          'pushableTags': ['pushable'],
          'noAnchorTags': ['chasm'],
          'lengthPadTags': ['length_pad'],
          'fillTargetTags': ['chasm'],
          'fillResultKind': 'bridge',
          'extendedLength': 2,
          'keyGateLinks': keyGate == null
              ? []
              : [
                  {
                    'socket': [1, 1],
                    'cells': [keyGate]
                  },
                ],
        },
      }
    ],
    'rules': [],
  }, id: 'rigid_pivot_test');
}

void main() {
  TurnEngine contactEngine(
      {bool enabled = true,
      bool loaded = false,
      List<int> anchor = const [1, 1],
      List<int> tip = const [2, 1],
      List<Map<String, dynamic>> ground = const [
        {
          'position': [1, 2],
          'kind': 'chasm'
        }
      ]}) {
    final game = _makeGame();
    if (enabled)
      game.systems.first.config.addAll({
        'hazardTags': ['chasm'],
        'hazardVariable': 'contacts'
      });
    return TurnEngine(
        game,
        LevelDefinition.fromJson({
          'id': 'contact',
          'board': {
            'size': [4, 4],
            'layers': {
              'ground': {'format': 'sparse', 'entries': ground},
              'actors': {
                'format': 'sparse',
                'entries': [
                  {'position': anchor, 'kind': 'anchor'},
                  {'position': tip, 'kind': loaded ? 'tip_loaded' : 'tip'}
                ]
              }
            }
          },
          'state': <String, dynamic>{},
          'goals': [],
          'loseConditions': [
            {
              'type': 'variable_threshold',
              'config': {
                'variable': 'contacts',
                'target': 1,
                'comparison': 'gte'
              }
            }
          ],
        }, game.layers));
  }

  test(
      'hazard landings lose for ordinary and loaded tips; preview and undo isolate state',
      () {
    for (final loaded in [false, true]) {
      final engine = contactEngine(loaded: loaded);
      expect(engine.state.variables['contacts'], 0);
      final preview = engine.previewTurn(const GameAction('pivot_cw'));
      expect(preview.accepted && preview.isLost, isTrue);
      expect(engine.state.variables['contacts'], 0);
      final result = engine.executeTurn(const GameAction('pivot_cw'));
      expect(result.accepted && result.isLost, isTrue);
      expect(engine.state.variables['contacts'], 1);
      expect(engine.undo(), isTrue);
      expect(engine.state.variables['contacts'], 0);
      expect(engine.isLost, isFalse);
    }
  });
  test('spanned and swept hazards do not count as endpoint contact', () {
    final engine = contactEngine(anchor: [
      0,
      1
    ], tip: [
      2,
      1
    ], ground: [
      {
        'position': [1, 1],
        'kind': 'chasm'
      },
      {
        'position': [1, 2],
        'kind': 'chasm'
      }
    ]);
    expect(engine.state.variables['contacts'], 0);
    expect(engine.executeTurn(const GameAction('pivot_cw')).accepted, isTrue);
    expect(engine.state.variables['contacts'], 0);
  });
  test('a length change can land on a hazard and lose', () {
    final engine = contactEngine(anchor: [
      0,
      1
    ], tip: [
      1,
      1
    ], ground: [
      {
        'position': [0, 1],
        'kind': 'pad'
      },
      {
        'position': [2, 1],
        'kind': 'chasm'
      }
    ]);
    expect(
        engine.executeTurn(const GameAction('toggle_length')).isLost, isTrue);
  });
  test('omitting hazard config preserves safe hovering', () {
    final engine = contactEngine(enabled: false);
    final result = engine.executeTurn(const GameAction('pivot_cw'));
    expect(result.accepted && !result.isLost, isTrue);
    expect(engine.state.variables.containsKey('contacts'), isFalse);
  });
  test('key gates settle on load, relock, reopen, and preserve labels', () {
    final game = _makeGame(keyGate: [3, 1]);
    final level = LevelDefinition.fromJson({
      'id': 'key_gate',
      'board': {
        'size': [5, 4],
        'layers': {
          'objects': {
            'format': 'sparse',
            'entries': [
              {
                'position': [1, 1],
                'kind': 'core'
              },
              {
                'position': [3, 1],
                'kind': 'gate_closed',
                'label': 'A'
              },
            ]
          },
          'actors': {
            'format': 'sparse',
            'entries': [
              {
                'position': [1, 2],
                'kind': 'anchor'
              },
              {
                'position': [1, 1],
                'kind': 'tip'
              },
            ]
          },
        }
      },
      'state': {},
      'goals': [],
    }, game.layers);
    final engine = TurnEngine(game, level);
    expect(engine.state.board.getEntity('objects', const Position(3, 1))?.kind,
        'gate_open');
    expect(engine.executeTurn(const GameAction('grab_drop')).accepted, isTrue);
    final gate = engine.state.board.getEntity('objects', const Position(3, 1));
    expect(gate?.kind, 'gate_closed');
    expect(gate?.params['label'], 'A');
    expect(engine.executeTurn(const GameAction('grab_drop')).accepted, isTrue);
    expect(engine.state.board.getEntity('objects', const Position(3, 1))?.kind,
        'gate_open');
  });
  test('key pickup cannot close a gate on a foot or the middle of the arm', () {
    final game = _makeGame(keyGate: [2, 1]);
    for (final anchorX in [2, 3]) {
      final level = LevelDefinition.fromJson({
        'id': 'blocked_close',
        'board': {
          'size': [5, 4],
          'layers': {
            'objects': {
              'format': 'sparse',
              'entries': [
                {
                  'position': [1, 1],
                  'kind': 'core'
                },
                {
                  'position': [2, 1],
                  'kind': 'gate_closed'
                },
              ]
            },
            'actors': {
              'format': 'sparse',
              'entries': [
                {
                  'position': [anchorX, 1],
                  'kind': 'anchor'
                },
                {
                  'position': [1, 1],
                  'kind': 'tip'
                },
              ]
            },
          }
        },
        'state': {},
        'goals': [],
      }, game.layers);
      final engine = TurnEngine(game, level);
      expect(
          engine.executeTurn(const GameAction('grab_drop')).accepted, isFalse);
      expect(engine.state.actionCount, 0);
      expect(
          engine.state.board.getEntity('objects', const Position(1, 1))?.kind,
          'core');
      expect(
          engine.state.board.getEntity('objects', const Position(2, 1))?.kind,
          'gate_open');
      expect(engine.state.board.getEntity('actors', const Position(1, 1))?.kind,
          'tip');
    }
  });
  test('swept wall vetoes pivot and swap_ends swaps anchor and tip', () {
    final game = _makeGame();
    final lvl = LevelDefinition.fromJson({
      'id': 't1',
      'board': {
        'size': [4, 4],
        'layers': {
          'objects': {
            'format': 'sparse',
            'entries': [
              {
                'position': [2, 1],
                'kind': 'wall'
              },
            ],
          },
          'actors': {
            'format': 'sparse',
            'entries': [
              {
                'position': [1, 2],
                'kind': 'anchor'
              },
              {
                'position': [1, 1],
                'kind': 'tip'
              },
            ],
          },
        },
      },
      'state': {},
      'goals': [],
    }, game.layers);
    final eng = TurnEngine(game, lvl);
    expect(eng.executeTurn(const GameAction('pivot_cw')).accepted, isFalse);
    expect(eng.executeTurn(const GameAction('swap_ends')).accepted, isTrue);
    expect(eng.state.board.getEntity('actors', const Position(1, 1))?.kind,
        'anchor');
    expect(
        eng.state.board.getEntity('actors', const Position(1, 2))?.kind, 'tip');
  });

  test('crate pushed tangentially into chasm creates bridge', () {
    final game = _makeGame();
    final lvl = LevelDefinition.fromJson({
      'id': 't2',
      'board': {
        'size': [5, 4],
        'layers': {
          'ground': {
            'format': 'sparse',
            'entries': [
              {
                'position': [2, 1],
                'kind': 'chasm'
              },
              {
                'position': [1, 2],
                'kind': 'pad'
              },
            ],
          },
          'objects': {
            'format': 'sparse',
            'entries': [
              {
                'position': [1, 1],
                'kind': 'crate'
              },
            ],
          },
          'actors': {
            'format': 'sparse',
            'entries': [
              {
                'position': [0, 2],
                'kind': 'anchor'
              },
              {
                'position': [0, 3],
                'kind': 'tip'
              },
            ],
          },
        },
      },
      'state': {},
      'goals': [],
    }, game.layers);
    final eng = TurnEngine(game, lvl);
    expect(eng.executeTurn(const GameAction('pivot_ccw')).accepted, isTrue);
    expect(eng.executeTurn(const GameAction('swap_ends')).accepted, isTrue);
    expect(eng.executeTurn(const GameAction('pivot_cw')).accepted, isTrue);
    expect(eng.state.board.getEntity('ground', const Position(2, 1))?.kind,
        'bridge');
    expect(eng.state.board.getEntity('objects', const Position(1, 1)), isNull);
  });

  test(
      'hazardActorKinds restricts hazard loss to loaded tip including pickup and spanning',
      () {
    final game = _makeGame();
    game.systems.first.config.addAll({
      'hazardTags': ['length_pad'],
      'hazardVariable': 'alarm',
      'hazardActorKinds': ['tip_loaded'],
    });
    // 1. Safe contact without key (tip and anchor), then loss when loaded tip lands.
    final lvl = LevelDefinition.fromJson({
      'id': 'alarm_test',
      'board': {
        'size': [4, 4],
        'layers': {
          'ground': {
            'format': 'sparse',
            'entries': [
              {
                'position': [2, 1],
                'kind': 'pad'
              }
            ]
          },
          'objects': {
            'format': 'sparse',
            'entries': [
              {
                'position': [1, 2],
                'kind': 'core'
              }
            ]
          },
          'actors': {
            'format': 'sparse',
            'entries': [
              {
                'position': [1, 1],
                'kind': 'anchor'
              },
              {
                'position': [1, 2],
                'kind': 'tip'
              },
            ]
          },
        },
      },
      'state': <String, dynamic>{},
      'goals': [],
      'loseConditions': [
        {
          'type': 'variable_threshold',
          'config': {'variable': 'alarm', 'target': 1, 'comparison': 'gte'}
        }
      ],
    }, game.layers);
    final eng = TurnEngine(game, lvl);
    // Empty tip lands on (2,1) -> safe; swap anchor onto (2,1) -> safe.
    final r1 = eng.executeTurn(const GameAction('pivot_ccw'));
    expect(r1.accepted && !r1.isLost, isTrue);
    final r2 = eng.executeTurn(const GameAction('swap_ends'));
    expect(r2.accepted && !r2.isLost, isTrue);
    // Swap back, pivot back to (1,2), pick up key, pivot CCW onto (2,1) while carrying -> accepted + immediate loss.
    expect(eng.executeTurn(const GameAction('swap_ends')).accepted, isTrue);
    expect(eng.executeTurn(const GameAction('pivot_cw')).accepted, isTrue);
    expect(eng.executeTurn(const GameAction('grab_drop')).accepted, isTrue);
    final rLoss = eng.executeTurn(const GameAction('pivot_ccw'));
    expect(rLoss.accepted && rLoss.isLost, isTrue);

    // 2. Pickup while standing on hazard tile triggers immediate loss.
    final engPickup = TurnEngine(
        game,
        LevelDefinition.fromJson({
          'id': 'alarm_pickup',
          'board': {
            'size': [4, 4],
            'layers': {
              'ground': {
                'format': 'sparse',
                'entries': [
                  {
                    'position': [2, 1],
                    'kind': 'pad'
                  }
                ]
              },
              'objects': {
                'format': 'sparse',
                'entries': [
                  {
                    'position': [2, 1],
                    'kind': 'core'
                  }
                ]
              },
              'actors': {
                'format': 'sparse',
                'entries': [
                  {
                    'position': [1, 1],
                    'kind': 'anchor'
                  },
                  {
                    'position': [2, 1],
                    'kind': 'tip'
                  },
                ]
              },
            },
          },
          'state': <String, dynamic>{},
          'goals': [],
          'loseConditions': [
            {
              'type': 'variable_threshold',
              'config': {'variable': 'alarm', 'target': 1, 'comparison': 'gte'}
            }
          ],
        }, game.layers));
    final rPickup = engPickup.executeTurn(const GameAction('grab_drop'));
    expect(rPickup.accepted && rPickup.isLost, isTrue);

    // 3. Arm spanning over hazard tile while carrying stays safe.
    final engSpan = TurnEngine(
        game,
        LevelDefinition.fromJson({
          'id': 'alarm_span',
          'board': {
            'size': [4, 4],
            'layers': {
              'ground': {
                'format': 'sparse',
                'entries': [
                  {
                    'position': [1, 1],
                    'kind': 'pad'
                  }
                ]
              },
              'actors': {
                'format': 'sparse',
                'entries': [
                  {
                    'position': [0, 1],
                    'kind': 'anchor'
                  },
                  {
                    'position': [2, 1],
                    'kind': 'tip_loaded'
                  },
                ]
              },
            },
          },
          'state': <String, dynamic>{},
          'goals': [],
          'loseConditions': [
            {
              'type': 'variable_threshold',
              'config': {'variable': 'alarm', 'target': 1, 'comparison': 'gte'}
            }
          ],
        }, game.layers));
    expect(engSpan.state.variables['alarm'], 0);
  });

  test('carry hides internal cargo params in text renderer and preserves equality', () {
    final game = _makeGame();
    TurnEngine makeEngine(String? label) {
      final entry = <String, dynamic>{'position': [2, 1], 'kind': 'core'};
      if (label != null) entry['label'] = label;
      return TurnEngine(game, LevelDefinition.fromJson({
        'id': 'cargo_render_$label',
        'board': {
          'size': [4, 4],
          'layers': {
            'objects': {'format': 'sparse', 'entries': [entry]},
            'actors': {'format': 'sparse', 'entries': [
              {'position': [1, 1], 'kind': 'anchor'},
              {'position': [2, 1], 'kind': 'tip'},
            ]},
          },
        },
        'state': <String, dynamic>{},
        'goals': [],
      }, game.layers));
    }

    final plain = makeEngine(null);
    expect(plain.executeTurn(const GameAction('grab_drop')).accepted, isTrue);
    expect(plain.state.board.getEntity('actors', const Position(2, 1))?.params, isEmpty);
    expect(TextRenderer.render(plain.state, game), isNot(contains('__rigid_pivot_cargo_params')));

    final a1 = makeEngine('alpha');
    final a2 = makeEngine('alpha');
    final b1 = makeEngine('beta');
    expect(a1.executeTurn(const GameAction('grab_drop')).accepted, isTrue);
    expect(a2.executeTurn(const GameAction('grab_drop')).accepted, isTrue);
    expect(b1.executeTurn(const GameAction('grab_drop')).accepted, isTrue);
    expect(
      a1.state.board.getEntity('actors', const Position(2, 1)),
      equals(a2.state.board.getEntity('actors', const Position(2, 1))),
    );
    expect(
      a1.state.board.getEntity('actors', const Position(2, 1)),
      isNot(equals(b1.state.board.getEntity('actors', const Position(2, 1)))),
    );
    expect(TextRenderer.render(a1.state, game), isNot(contains('__rigid_pivot_cargo_params')));
    expect(a1.executeTurn(const GameAction('grab_drop')).accepted, isTrue);
    expect(a1.state.board.getEntity('objects', const Position(2, 1))?.params['label'], 'alpha');
  });
}
