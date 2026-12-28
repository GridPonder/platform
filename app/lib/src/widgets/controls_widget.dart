import 'dart:math' show pi;
import 'package:flutter/material.dart';
import 'package:gridponder_engine/engine.dart';
import '../services/hint_service.dart';
import 'board_renderer.dart' show cellNamedColor;
import 'network_controls.dart';
import 'network_input_controller.dart';
import 'network_presentation.dart';

typedef ActionCallback = void Function(GameAction action);

/// Renders the board and the action/control button row.
/// Gesture (swipe) detection is handled by the parent screen so it covers
/// the full screen area.
class ControlsWidget extends StatefulWidget {
  final ActionCallback onAction;
  final VoidCallback onUndo;
  final VoidCallback onReset;
  final VoidCallback onExit;
  final VoidCallback? onHint;
  final VoidCallback? onSolve;
  final VoidCallback? onTeach;
  final bool canUndo;
  final GameDefinition game;
  final List<HintStatus> hintStatuses;
  /// If non-null, only these action IDs are currently applicable.
  /// Others are rendered grayed out.
  final Set<String>? availableActionIds;
  /// Whether unavailable parameterless commands reject taps at the UI.
  final bool disableUnavailableCommands;
  /// Entity kinds currently present anywhere on the board. An action whose
  /// `entityKind` requirement (see [ActionDef]) isn't met by this set is
  /// omitted entirely, not just grayed out — e.g. the excavator's drop
  /// button doesn't appear on a level with no excavator kind on the board.
  final Set<String>? presentEntityKinds;
  /// Action ids to omit entirely rather than gray out — for a mechanic the
  /// current level hasn't introduced at all, not one that's merely
  /// inapplicable this turn. Distinct from [availableActionIds]: those still
  /// render (dimmed), these don't render at all.
  final Set<String>? hiddenActionIds;
  /// Action id → the resolved sprite of the entity kind that action places,
  /// for a `terrain_edit`-backed placement button (e.g. `place_backslash` →
  /// the mirror's own PNG). Previews exactly what tapping the button will
  /// place instead of a generic icon; an action with no entry here (or no
  /// sprite for its placed kind) keeps its icon.
  final Map<String, ImageProvider>? actionSprites;
  /// Pack-specific colour overrides forwarded to [cellNamedColor] when
  /// drawing colour-pick action swatches. Pass `theme.palette` from the
  /// caller; null falls back to the renderer's built-in palette.
  final Map<String, String>? palette;
  /// Theme gesture bindings, used to suppress the on-screen button for an
  /// action that the pack has bound to a non-button gesture (e.g.
  /// `key_press`) and *not* also to a button — lets a game offer
  /// keyboard-only controls for some actions instead of a full row of
  /// buttons. An action with no gestureMap entry at all, or with a `button`
  /// entry, still gets its default auto-rendered button.
  final List<GestureBinding>? gestureMap;
  /// Replaces Undo with a visible Restart button. For restricted-information
  /// play, where undo is disabled and restarting is the only way back.
  final bool showRestart;
  final Map<String, dynamic> publicVariables;
  final bool enabled;
  final NetworkInputController? networkInputController;
  /// The level's network with all public fields. Without it, a network's
  /// panel falls back to the fields its `readouts` copy into variables.
  final NetworkView? networkView;

  const ControlsWidget({
    super.key,
    required this.onAction,
    required this.onUndo,
    required this.onReset,
    required this.onExit,
    this.onHint,
    this.onSolve,
    this.onTeach,
    required this.canUndo,
    required this.game,
    this.hintStatuses = const [],
    this.availableActionIds,
    this.disableUnavailableCommands = false,
    this.presentEntityKinds,
    this.hiddenActionIds,
    this.actionSprites,
    this.palette,
    this.gestureMap,
    this.showRestart = false,
    this.publicVariables = const {},
    this.enabled = true,
    this.networkInputController,
    this.networkView,
  });

  @override
  State<ControlsWidget> createState() => _ControlsWidgetState();
}

class _ControlsWidgetState extends State<ControlsWidget> {
  /// Action ids bound to at least one gesture, but never to a `button`
  /// gesture — these are keyboard/gesture-only by the pack's own theme and
  /// should not get an auto-rendered control button.
  Set<String> get _keyboardOnlyActionIds {
    final map = widget.gestureMap;
    if (map == null) return const {};
    final bound = <String>{};
    final viaButton = <String>{};
    for (final binding in map) {
      bound.add(binding.action);
      if (binding.gesture == 'button') viaButton.add(binding.action);
    }
    return bound.difference(viaButton);
  }

  List<ActionDef> get _buttonActions {
    final hidden = _keyboardOnlyActionIds;
    final explicitlyHidden = widget.hiddenActionIds ?? const {};
    return widget.game.actions
        .where((a) => a.id != 'move' && a.id != 'diagonal_swap')
        .where((a) => !hidden.contains(a.id))
        .where((a) => !explicitlyHidden.contains(a.id))
        .where((a) =>
            a.entityKind == null ||
            widget.presentEntityKinds == null ||
            a.entityKind!.any(widget.presentEntityKinds!.contains))
        .toList();
  }

  bool get _hasDiagonalSwap =>
      widget.game.actions.any((a) => a.id == 'diagonal_swap');

  @override
  Widget build(BuildContext context) {
    final networks = widget.game.systems
        .where((s) => s.enabled && s.type == 'state_network').toList();
    final networkActions = <String>{
      for (final s in networks)
        ...((s.config['controls'] as Map?)?.keys.cast<String>() ?? <String>[]),
    };
    final actions = _buttonActions
        .where((a) => !networkActions.contains(a.id))
        .map((a) => _actionButton(a)).toList();
    final panels = [
      for (final s in networks)
        NetworkControls(
          key: ValueKey(s.id),
          view: widget.networkView?.systemId == s.id
              ? widget.networkView!
              : NetworkView(s.config, {
                  for (final e in (s.config['readouts'] as Map? ?? {}).entries)
                    e.key as String: widget.publicVariables[e.value],
                }),
          inputController: widget.networkInputController,
          enabled: widget.enabled,
          onAction: widget.onAction,
        ),
    ];
    final controlButtons = <Widget>[
        if (widget.hintStatuses.isNotEmpty)
          _HintBtn(statuses: widget.hintStatuses, onTap: widget.onHint),
        if (widget.onTeach != null)
          _CtrlBtn(icon: Icons.school_outlined, label: 'Teach me', onTap: widget.onTeach),
        if (widget.onSolve != null)
          _CtrlBtn(
            icon: Icons.skip_next,
            label: 'Solve',
            onTap: widget.onSolve,
          ),
        if (widget.showRestart)
          _CtrlBtn(
            icon: Icons.refresh,
            label: 'Restart',
            onTap: widget.onReset,
          )
        else
          _CtrlBtn(
            icon: Icons.undo,
            label: 'Undo (Z)',
            onTap: widget.canUndo ? widget.onUndo : null,
            onLongPress: widget.onReset,
          ),
        _CtrlBtn(
          icon: Icons.exit_to_app,
          label: 'Exit',
          onTap: widget.onExit,
        ),
      ];
    final controls = widget.game.ui.goalPreviewSize == null
        ? Row(mainAxisAlignment: MainAxisAlignment.center, children: controlButtons)
        : Wrap(
            alignment: WrapAlignment.center,
            crossAxisAlignment: WrapCrossAlignment.center,
            runSpacing: 4,
            children: controlButtons,
          );

    final diagBtns = _hasDiagonalSwap
        ? _DiagonalSwapBtns(
            onTap: (dir) =>
                widget.onAction(GameAction('diagonal_swap', {'direction': dir})),
          )
        : null;

    if (actions.isEmpty && diagBtns == null && panels.isEmpty) return controls;

    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        if (panels.isNotEmpty)
          ConstrainedBox(
            constraints: BoxConstraints(
              maxHeight: MediaQuery.sizeOf(context).height * .32,
            ),
            child: SingleChildScrollView(child: Column(children: panels)),
          ),
        if (diagBtns != null) ...[diagBtns, const SizedBox(height: 6)],
        if (actions.isNotEmpty) ...[
          Wrap(
            alignment: WrapAlignment.center,
            spacing: 6,
            runSpacing: 6,
            children: actions,
          ),
          const SizedBox(height: 6),
        ],
        controls,
      ],
    );
  }

  Widget _actionButton(ActionDef actionDef) {
    if (actionDef.params.isEmpty) {
      // Colour-pick actions render as a swatch button. The colour name comes
      // from the action's `color` field in game.json (resolved via the named
      // palette), so the renderer doesn't have to recognise any id-prefix
      // convention like flood_<colour>.
      if (actionDef.color != null) {
        final color = _floodColor(actionDef.color!);
        final available = widget.availableActionIds == null ||
            widget.availableActionIds!.contains(actionDef.id);
        return _ColorBtn(
          color: color,
          available: available,
          onTap: () => widget.onAction(GameAction(actionDef.id, {})),
        );
      }

      final icon = switch (actionDef.id) {
        'rotate' => Icons.rotate_right,
        'pivot_cw' => Icons.rotate_right,
        'pivot_ccw' => Icons.rotate_left,
        'swap_ends' => Icons.swap_horiz,
        'toggle_length' => Icons.open_in_full,
        'grab_drop' => Icons.pan_tool_alt_outlined,
        'flip' => Icons.flip,
        'clone' => Icons.blur_on,
        'drop_rock' => Icons.download,
        'fire_up' => Icons.arrow_upward,
        'fire_down' => Icons.arrow_downward,
        'fire_left' => Icons.arrow_back,
        'fire_right' => Icons.arrow_forward,
        'place_backslash' => Icons.south_east,
        'place_forward_slash' => Icons.north_east,
        _ => Icons.play_arrow_outlined,
      };
      final label = actionDef.label ?? switch (actionDef.id) {
        'rotate' => 'Rotate',
        'pivot_cw' => 'Pivot ↻',
        'pivot_ccw' => 'Pivot ↺',
        'swap_ends' => 'Swap Ends',
        'toggle_length' => 'Length',
        'grab_drop' => 'Grab / Drop',
        'flip' => 'Flip',
        'clone' => 'Clone',
        'drop_rock' => 'Drop',
        'fire_up' => 'Fire ↑',
        'fire_down' => 'Fire ↓',
        'fire_left' => 'Fire ←',
        'fire_right' => 'Fire →',
        'place_backslash' => 'Place \\',
        'place_forward_slash' => 'Place /',
        _ => actionDef.id,
      };
      return _CtrlBtn(
        icon: icon,
        image: widget.actionSprites?[actionDef.id],
        label: label,
        onTap: !widget.disableUnavailableCommands ||
                widget.availableActionIds == null ||
                widget.availableActionIds!.contains(actionDef.id)
            ? () => widget.onAction(GameAction(actionDef.id, {}))
            : null,
      );
    }
    return const SizedBox.shrink();
  }

  /// Map a colour name (e.g. "red") to a display Color.
  Color _floodColor(String name) =>
      cellNamedColor(name, palette: widget.palette);
}

// ---------------------------------------------------------------------------

class _HintBtn extends StatelessWidget {
  final List<HintStatus> statuses;
  final VoidCallback? onTap;

  const _HintBtn({required this.statuses, this.onTap});

  bool get _anyAvailable => statuses.any((s) => s.isAvailable && !s.isUsed);

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: Container(
        margin: const EdgeInsets.symmetric(horizontal: 8),
        padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 16),
        decoration: BoxDecoration(
          color: _anyAvailable ? Colors.blue.shade100 : Colors.grey.shade100,
          borderRadius: BorderRadius.circular(8),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(
                  Icons.lightbulb_outline,
                  size: 20,
                  color: _anyAvailable
                      ? Colors.blue.shade700
                      : Colors.grey.shade400,
                ),
                const SizedBox(width: 4),
                ...statuses.map((s) => _dot(s)),
              ],
            ),
            const SizedBox(height: 2),
            Text(
              'Hint',
              style: TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w500,
                color: _anyAvailable
                    ? Colors.blue.shade700
                    : Colors.grey.shade400,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _dot(HintStatus s) {
    final Color color;
    final IconData icon;
    if (s.isUsed) {
      color = Colors.green;
      icon = Icons.check_circle;
    } else if (s.isAvailable) {
      color = Colors.blue;
      icon = Icons.circle;
    } else {
      color = Colors.grey.shade400;
      icon = Icons.circle_outlined;
    }
    return Padding(
      padding: const EdgeInsets.only(left: 2),
      child: Icon(icon, size: 11, color: color),
    );
  }
}

// ---------------------------------------------------------------------------

/// Coloured drop button for flood_<colour> actions.
/// Uses a pill shape matching the other control buttons, with a water-drop
/// icon tinted in the flood colour — works well both available and grayed.
class _ColorBtn extends StatelessWidget {
  final Color color;
  final bool available;
  final VoidCallback onTap;

  const _ColorBtn({required this.color, required this.available, required this.onTap});

  @override
  Widget build(BuildContext context) {
    final fg = available ? color : color.withAlpha(80);
    final bg = available ? color.withAlpha(30) : Colors.grey.shade100;
    return GestureDetector(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 14),
        decoration: BoxDecoration(
          color: bg,
          borderRadius: BorderRadius.circular(8),
          border: available
              ? Border.all(color: color.withAlpha(120), width: 1.5)
              : Border.all(color: Colors.grey.shade300),
        ),
        child: Icon(Icons.water_drop, size: 22, color: fg),
      ),
    );
  }
}

// ---------------------------------------------------------------------------

/// Two diagonal-swap buttons: one per distinct diagonal of the 2×2 overlay.
/// up_left  (↖) swaps top-left ↔ bottom-right (the "\" diagonal).
/// up_right (↗) swaps top-right ↔ bottom-left (the "/" diagonal).
class _DiagonalSwapBtns extends StatelessWidget {
  final void Function(String direction) onTap;
  const _DiagonalSwapBtns({required this.onTap});

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        _diagBtn('up_left',  -3 * pi / 4), // ↖  top-left ↔ bottom-right
        const SizedBox(width: 10),
        _diagBtn('up_right', -pi / 4),     // ↗  top-right ↔ bottom-left
      ],
    );
  }

  Widget _diagBtn(String direction, double angle) {
    return GestureDetector(
      onTap: () => onTap(direction),
      child: Container(
        margin: const EdgeInsets.symmetric(horizontal: 8),
        padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 20),
        decoration: BoxDecoration(
          color: Colors.grey.shade200,
          borderRadius: BorderRadius.circular(8),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Transform.rotate(
              angle: angle,
              child: Icon(Icons.arrow_forward,
                  size: 22, color: Colors.grey.shade700),
            ),
            const SizedBox(height: 2),
            Text(
              'Swap',
              style: TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w500,
                color: Colors.grey.shade700,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------

class _CtrlBtn extends StatelessWidget {
  final IconData icon;
  final ImageProvider? image;
  final String label;
  final VoidCallback? onTap;
  final VoidCallback? onLongPress;

  const _CtrlBtn({
    required this.icon,
    this.image,
    required this.label,
    this.onTap,
    this.onLongPress,
  });

  @override
  Widget build(BuildContext context) {
    final enabled = onTap != null;
    return GestureDetector(
      onTap: onTap,
      onLongPress: onLongPress,
      child: Container(
        margin: const EdgeInsets.symmetric(horizontal: 8),
        padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 20),
        decoration: BoxDecoration(
          color: enabled ? Colors.grey.shade200 : Colors.grey.shade100,
          borderRadius: BorderRadius.circular(8),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            image != null
                ? Opacity(
                    opacity: enabled ? 1.0 : 0.4,
                    child: Image(
                      image: image!,
                      width: 22,
                      height: 22,
                      fit: BoxFit.contain,
                    ),
                  )
                : Icon(icon,
                    color:
                        enabled ? Colors.grey.shade700 : Colors.grey.shade400,
                    size: 22),
            const SizedBox(height: 2),
            Text(
              label,
              style: TextStyle(
                color: enabled
                    ? Colors.grey.shade700
                    : Colors.grey.shade400,
                fontSize: 11,
                fontWeight: FontWeight.w500,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
