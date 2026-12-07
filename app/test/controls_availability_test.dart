import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:gridponder_app/src/widgets/controls_widget.dart';
import 'package:gridponder_engine/engine.dart';

void main() {
  testWidgets('only opted-in controls suppress unavailable command taps', (
    tester,
  ) async {
    final game = GameDefinition.fromJson({
      'actions': [
        {'id': 'wait', 'label': 'Wait'},
      ],
    }, id: 'command_availability_test');
    final actions = <String>[];
    Future<void> render({required bool disable}) => tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: ControlsWidget(
            onAction: (action) => actions.add(action.actionId),
            onUndo: () {},
            onReset: () {},
            onExit: () {},
            canUndo: false,
            game: game,
            availableActionIds: const {},
            disableUnavailableCommands: disable,
          ),
        ),
      ),
    );

    await render(disable: false);
    await tester.tap(find.text('Wait'));
    expect(actions, ['wait']);

    await render(disable: true);
    await tester.tap(find.text('Wait'));
    expect(actions, ['wait']);
  });
}
