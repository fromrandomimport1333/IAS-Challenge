import 'package:flutter/material.dart';

import '../api/api_client.dart';
import '../api/models.dart';
import '../config.dart';
import '../session.dart';
import '../util/format.dart';
import '../widgets/command_flow.dart';
import '../widgets/common.dart';
import '../widgets/polling.dart';
import '../widgets/value_card.dart';
import 'reading_screen.dart';

/// Live tab: the water now, what the actuators do, and the manual overrides.
///
/// The tank summary comes from the home screen (it polls it for the bell
/// too). This tab polls only the controls: which overrides are running.
class LiveTab extends StatefulWidget {
  const LiveTab({
    super.key,
    required this.session,
    required this.tank,
    required this.active,
    required this.onRefreshTank,
  });

  final Session session;

  /// null until the first answer of the server.
  final TankSummary? tank;

  /// true while this tab is on screen.
  final bool active;
  final Future<void> Function() onRefreshTank;

  @override
  State<LiveTab> createState() => _LiveTabState();
}

class _LiveTabState extends State<LiveTab> with Polling<LiveTab> {
  Controls? _controls;
  String? _error;

  @override
  Duration get pollEvery => AppConfig.refreshEvery;

  @override
  void initState() {
    super.initState();
    if (widget.active) startPolling();
  }

  // Called when the home screen rebuilds this tab with new values, such as
  // "active" changing because the user picked another tab.
  @override
  void didUpdateWidget(covariant LiveTab oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.active && !oldWidget.active) startPolling();
    if (!widget.active && oldWidget.active) stopPolling();
  }

  @override
  Future<void> refresh() async {
    try {
      final controls = await widget.session.api.controls();
      if (!mounted) return;
      setState(() {
        _controls = controls;
        _error = null;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _error = e.message);
    }
  }

  Future<void> _refreshAll() async {
    await Future.wait([widget.onRefreshTank(), refresh()]);
  }

  void _openChart(String quantity, Reading reading) {
    Navigator.of(context).push(MaterialPageRoute(
      builder: (_) => ReadingScreen(
        session: widget.session,
        quantity: quantity,
        unit: reading.unit,
        thresholds: reading.thresholds,
      ),
    ));
  }

  Future<void> _turnOn(ActuatorControl actuator, int maxDurationS) async {
    final choices = AppConfig.overrideMinutes.where((m) => m * 60 <= maxDurationS).toList();
    if (choices.isEmpty) choices.add(1);
    final choice = await showDialog<_OnChoice>(
      context: context,
      builder: (_) => _DurationDialog(label: actuator.label, choices: choices),
    );
    if (choice == null || !mounted) return;
    final api = widget.session.api;
    final done = await runTwoStepCommand(
      context,
      api,
      () => api.prepareOverride(actuator.name, 'on', durationS: choice.minutes * 60, reason: choice.reason),
    );
    if (done != null) await _refreshAll();
  }

  Future<void> _turnOff(ActuatorControl actuator) async {
    final api = widget.session.api;
    final done = await runTwoStepCommand(context, api, () => api.prepareOverride(actuator.name, 'off'));
    if (done != null) await _refreshAll();
  }

  @override
  Widget build(BuildContext context) {
    final tank = widget.tank;
    if (tank == null) {
      return const Center(child: Text('Loading the tank...'));
    }
    final others = tank.readings.keys.where((q) => !AppConfig.mainReadings.contains(q)).toList()..sort();
    // RefreshIndicator: pull the list down to refresh at once.
    return RefreshIndicator(
      onRefresh: _refreshAll,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          _StatusRow(tank: tank),
          const SizedBox(height: 12),
          for (final quantity in AppConfig.mainReadings)
            ValueCard(
              name: AppConfig.nameOf(quantity),
              reading: tank.readings[quantity],
              decimals: AppConfig.decimalsOf(quantity),
              onTap: tank.readings[quantity] == null
                  ? null
                  : () => _openChart(quantity, tank.readings[quantity]!),
            ),
          if (others.isNotEmpty)
            SectionCard(
              icon: Icons.list_alt,
              title: 'Other readings',
              child: Column(
                children: [
                  for (final quantity in others)
                    ListTile(
                      dense: true,
                      contentPadding: EdgeInsets.zero,
                      title: Text(AppConfig.nameOf(quantity)),
                      trailing: Text(withUnit(tank.readings[quantity]!.value, tank.readings[quantity]!.unit,
                          AppConfig.decimalsOf(quantity))),
                      onTap: () => _openChart(quantity, tank.readings[quantity]!),
                    ),
                ],
              ),
            ),
          SectionCard(icon: Icons.toggle_on, title: 'Actuators', child: _ActuatorStates(tank: tank)),
          SectionCard(icon: Icons.tune, title: 'Manual override', child: _overrides(context)),
        ],
      ),
    );
  }

  Widget _overrides(BuildContext context) {
    final controls = _controls;
    final small = Theme.of(context).textTheme.bodySmall;
    if (controls == null) return Text(_error ?? 'Loading...', style: small);
    final canCommand = widget.session.user.isOperator;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (_error != null) ErrorText(_error!),
        Text(
          'An override switches an actuator on for a set time. When the time is up, '
          'the node goes back to its automatic regulation.',
          style: small,
        ),
        const SizedBox(height: 8),
        for (final actuator in controls.actuators)
          _OverrideRow(
            actuator: actuator,
            canCommand: canCommand,
            onOn: () => _turnOn(actuator, controls.maxDurationS),
            onOff: () => _turnOff(actuator),
          ),
        if (!canCommand)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text('Only operators can send commands.', style: small),
          ),
      ],
    );
  }
}

/// What the server can say about the node, the mode, and when the node was last heard.
class _StatusRow extends StatelessWidget {
  const _StatusRow({required this.tank});

  final TankSummary tank;

  /// One chip per state the server reports. "No link to the broker" is amber,
  /// not red: the node may be fine, but nobody can see it from here.
  static StatusChip _nodeChip(String state) => switch (state) {
        'online' => const StatusChip('Node online', color: Levels.ok, icon: Icons.wifi),
        'waiting' => const StatusChip('Waiting for the node', color: Levels.off, icon: Icons.hourglass_empty),
        'silent' => const StatusChip('No data from the node', color: Levels.critical, icon: Icons.wifi_off),
        'no_broker' => const StatusChip('No link to the broker', color: Levels.warning, icon: Icons.link_off),
        _ => const StatusChip('Node offline', color: Levels.critical, icon: Icons.wifi_off),
      };

  @override
  Widget build(BuildContext context) {
    final node = tank.node;
    final mode = tank.mode;
    final small = Theme.of(context).textTheme.bodySmall;
    final now = DateTime.now();
    final brokerLost = node.state == 'no_broker' && tank.brokerSince != null;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Wrap(
          spacing: 8,
          runSpacing: 8,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            _nodeChip(node.state),
            StatusChip(modeLabel(mode), color: mode == 'auto' ? Levels.ok : Levels.warning),
            Text(
              brokerLost
                  ? 'Broker lost ${ago(tank.brokerSince, now)} · node last heard ${ago(node.lastSeen, now)}'
                  : 'Last heard ${ago(node.lastSeen, now)}',
              style: small,
            ),
          ],
        ),
        // The readings, the mode and the actuators are what the node last sent:
        // say so whenever the server cannot vouch for them.
        if (node.state != 'online')
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text('The values below are the last ones received.', style: small),
          ),
      ],
    );
  }
}

/// Every actuator the node reports, on or off.
class _ActuatorStates extends StatelessWidget {
  const _ActuatorStates({required this.tank});

  final TankSummary tank;

  @override
  Widget build(BuildContext context) {
    if (tank.actuators.isEmpty) {
      return Text('The node has not reported its actuators yet.', style: Theme.of(context).textTheme.bodySmall);
    }
    // In the order of the server's labels (the report's order), then any other.
    final names = [
      ...tank.labels.keys.where(tank.actuators.containsKey),
      ...tank.actuators.keys.where((name) => !tank.labels.containsKey(name)),
    ];
    return Column(
      children: [
        for (final name in names)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 4),
            child: Row(
              children: [
                Icon(tank.actuators[name]! ? Icons.toggle_on : Icons.toggle_off,
                    color: tank.actuators[name]! ? Levels.ok : Levels.off, size: 28),
                const SizedBox(width: 12),
                Expanded(child: Text(tank.label(name))),
                Text(
                  tank.actuators[name]! ? 'ON' : 'OFF',
                  style: TextStyle(
                    fontWeight: FontWeight.w700,
                    color: tank.actuators[name]! ? Levels.ok : Levels.off,
                  ),
                ),
              ],
            ),
          ),
      ],
    );
  }
}

/// One actuator of the manual override: its state, and On / Off buttons.
class _OverrideRow extends StatelessWidget {
  const _OverrideRow({required this.actuator, required this.canCommand, required this.onOn, required this.onOff});

  final ActuatorControl actuator;
  final bool canCommand;
  final VoidCallback onOn;
  final VoidCallback onOff;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final until = actuator.overrideUntil;
    final String state;
    if (actuator.on == null) {
      state = 'State not reported yet';
    } else if (until != null) {
      state = 'ON, manual until ${clock(until)}';
    } else {
      state = '${actuator.on! ? 'ON' : 'OFF'}, automatic';
    }
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(actuator.label, style: theme.textTheme.titleSmall),
                Text(state, style: theme.textTheme.bodySmall?.copyWith(color: until != null ? Levels.warning : null)),
              ],
            ),
          ),
          if (canCommand) ...[
            OutlinedButton(
              // Off is offered only when there is something to switch off.
              onPressed: (until != null || actuator.on == true) ? onOff : null,
              child: const Text('Off'),
            ),
            const SizedBox(width: 8),
            FilledButton.tonal(onPressed: onOn, child: const Text('On...')),
          ],
        ],
      ),
    );
  }
}

/// What the operator chose in the duration dialog.
class _OnChoice {
  const _OnChoice(this.minutes, this.reason);

  final int minutes;
  final String reason;
}

/// "For how long?" before switching an actuator on. It is a StatefulWidget so
/// that it owns its text controller and frees it only once the dialog is gone.
class _DurationDialog extends StatefulWidget {
  const _DurationDialog({required this.label, required this.choices});

  final String label;
  final List<int> choices; // in minutes

  @override
  State<_DurationDialog> createState() => _DurationDialogState();
}

class _DurationDialogState extends State<_DurationDialog> {
  // late: computed the first time it is read, when widget is available.
  late int _minutes = widget.choices.contains(15) ? 15 : widget.choices.first;
  final _reason = TextEditingController();

  @override
  void dispose() {
    _reason.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text('Switch on: ${widget.label}'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text('For how long?'),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            children: [
              for (final minutes in widget.choices)
                ChoiceChip(
                  label: Text(durationText(minutes * 60)),
                  selected: _minutes == minutes,
                  onSelected: (_) => setState(() => _minutes = minutes),
                ),
            ],
          ),
          const SizedBox(height: 16),
          TextField(
            controller: _reason,
            maxLength: 200,
            decoration: const InputDecoration(labelText: 'Reason (optional)', border: OutlineInputBorder()),
          ),
        ],
      ),
      actions: [
        TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Cancel')),
        FilledButton(
          onPressed: () => Navigator.of(context).pop(_OnChoice(_minutes, _reason.text.trim())),
          child: const Text('Next'),
        ),
      ],
    );
  }
}
