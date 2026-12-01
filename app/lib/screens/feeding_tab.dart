import 'dart:math' as math;

import 'package:fl_chart/fl_chart.dart';
import 'package:flutter/material.dart';

import '../api/api_client.dart';
import '../api/models.dart';
import '../config.dart';
import '../session.dart';
import '../util/format.dart';
import '../widgets/command_flow.dart';
import '../widgets/common.dart';
import '../widgets/line_chart_box.dart';
import '../widgets/polling.dart';

/// Feeding tab: the feeding gate, the meal in progress (or the last one) as
/// the camera sees it, the buttons, today's plan, and the appetite.
///
/// A meal is never "feed X grams": it is a meal with a cap. The feeder gives
/// pulse after pulse; the camera stops it when the fish stop eating, and the
/// cap is the most it can give. The gate on the server sets the cap from the
/// water: allow, reduce or suspend.
class FeedingTab extends StatefulWidget {
  const FeedingTab({super.key, required this.session, required this.active});

  final Session session;
  final bool active;

  @override
  State<FeedingTab> createState() => _FeedingTabState();
}

class _FeedingTabState extends State<FeedingTab> with Polling<FeedingTab> {
  FeedingStatus? _status;
  List<Meal>? _meals; // the last 7 days, for the appetite chart
  String _mealKey = ''; // changes when a meal starts or ends: time to reload the history
  String? _error;
  bool _stopping = false;

  @override
  Duration get pollEvery => AppConfig.feedingEvery;

  @override
  void initState() {
    super.initState();
    if (widget.active) startPolling();
  }

  @override
  void didUpdateWidget(covariant FeedingTab oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.active && !oldWidget.active) startPolling();
    if (!widget.active && oldWidget.active) stopPolling();
  }

  @override
  Future<void> refresh() async {
    final api = widget.session.api;
    try {
      final status = await api.feeding();
      final meal = status.meal;
      final key = meal == null ? '' : '${meal.id}:${meal.status}';
      var meals = _meals;
      if (meals == null || key != _mealKey) meals = await api.meals(days: 7);
      if (!mounted) return;
      setState(() {
        _status = status;
        _meals = meals;
        _mealKey = key;
        _error = null;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _error = e.message);
    }
  }

  Future<void> _startMeal(Gate gate, String cameraStop) async {
    final cap = await showDialog<double>(
      context: context,
      builder: (_) => _CapDialog(gate: gate, cameraStop: cameraStop),
    );
    if (cap == null || !mounted) return;
    final api = widget.session.api;
    await runTwoStepCommand(context, api, () => api.prepareMeal(capG: cap));
    await refresh();
  }

  Future<void> _stopMeal() async {
    final yes = await askYesNo(
      context,
      'Stop the meal?',
      'The feeder stops now. The grams already given are logged.',
      'Stop',
    );
    if (!yes || !mounted) return;
    final messenger = ScaffoldMessenger.of(context);
    setState(() => _stopping = true);
    try {
      // Stopping is the safe direction: the server sends it at once, no second step.
      final done = await widget.session.api.stopMeal();
      messenger.showSnackBar(SnackBar(content: Text(done.outcome)));
    } on ApiException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.message)));
    }
    if (mounted) setState(() => _stopping = false);
    await refresh();
  }

  Future<void> _skipNext(Slot? next) async {
    final which = next == null ? 'the next planned meal' : 'the ${next.slot} meal';
    final yes = await askYesNo(context, 'Skip a meal?', 'Skip $which? This cannot be undone from the app.', 'Skip');
    if (!yes || !mounted) return;
    final messenger = ScaffoldMessenger.of(context);
    try {
      final slot = await widget.session.api.skipNextMeal();
      messenger.showSnackBar(SnackBar(content: Text('The $slot meal is skipped.')));
    } on ApiException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.message)));
    }
    await refresh();
  }

  @override
  Widget build(BuildContext context) {
    final status = _status;
    if (status == null) return Center(child: Text(_error ?? 'Loading...'));
    final meal = status.meal;
    return RefreshIndicator(
      onRefresh: refresh,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (_error != null) ErrorText(_error!),
          _GateCard(gate: status.gate, cameraStop: status.cameraStop),
          if (meal != null) _MealCard(meal: meal),
          _controls(context, status),
          _PlanCard(slots: status.slots),
          _AppetiteCard(appetite: status.appetite, meals: _meals ?? const []),
        ],
      ),
    );
  }

  Widget _controls(BuildContext context, FeedingStatus status) {
    final small = Theme.of(context).textTheme.bodySmall;
    if (!widget.session.user.isOperator) {
      return SectionCard(
        icon: Icons.pan_tool,
        title: 'Feeding controls',
        child: Text('Only operators can start, stop or skip meals.', style: small),
      );
    }
    final gate = status.gate;
    final meal = status.meal;
    final busy = meal != null && meal.inProgress;
    final stoppable = meal != null && meal.canStop;
    final suspended = gate.decision == 'suspend';
    Slot? next;
    for (final slot in status.slots) {
      if (slot.state == 'next') next = slot;
    }
    return SectionCard(
      icon: Icons.pan_tool,
      title: 'Feeding controls',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              FilledButton.icon(
                onPressed: (busy || suspended) ? null : () => _startMeal(gate, status.cameraStop),
                icon: const Icon(Icons.play_arrow),
                label: const Text('Start a meal'),
              ),
              OutlinedButton.icon(
                onPressed: (stoppable && !_stopping) ? _stopMeal : null,
                icon: const Icon(Icons.stop),
                label: const Text('Stop'),
              ),
              OutlinedButton.icon(
                onPressed: () => _skipNext(next),
                icon: const Icon(Icons.skip_next),
                label: const Text('Skip next'),
              ),
            ],
          ),
          const SizedBox(height: 8),
          if (suspended) Text('Start is off: the gate suspends feeding (see why above).', style: small),
          if (busy) Text('Start is off: a meal is in progress.', style: small),
        ],
      ),
    );
  }
}

/// The gate's decision for the next meal, and why.
class _GateCard extends StatelessWidget {
  const _GateCard({required this.gate, required this.cameraStop});

  final Gate gate;
  final String cameraStop;

  @override
  Widget build(BuildContext context) {
    final small = Theme.of(context).textTheme.bodySmall;
    final (label, color, text) = switch (gate.decision) {
      'allow' => ('Allow', Levels.ok, 'Next meal: up to ${grams(gate.capG)}.'),
      'reduce' => ('Reduce', Levels.warning, 'Next meal reduced to ${grams(gate.capG)}.'),
      _ => ('Suspend', Levels.critical, 'No meal for now.'),
    };
    return SectionCard(
      icon: Icons.check_circle,
      title: 'Feeding gate',
      trailing: StatusChip(label, color: color),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(text, style: Theme.of(context).textTheme.titleSmall),
          if (gate.decision != 'suspend') Text('Highest cap allowed now: ${grams(gate.maxCapG)}.', style: small),
          for (final reason in gate.reasons)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Icon(Icons.chevron_right, size: 16, color: color),
                  const SizedBox(width: 4),
                  Expanded(child: Text(reason)),
                ],
              ),
            ),
          const SizedBox(height: 10),
          Text(
            cameraStop == 'active'
                ? 'Camera stop: active. The camera stops the feeder when the fish stop eating.'
                : 'Camera stop: shadow (proof of concept). The camera\'s stop is recorded, '
                    'and the feeder goes on to the cap.',
            style: small,
          ),
        ],
      ),
    );
  }
}

/// The meal in progress, or the last one: grams against the cap, and the camera.
class _MealCard extends StatelessWidget {
  const _MealCard({required this.meal});

  final Meal meal;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final small = theme.textTheme.bodySmall;
    final progress = meal.capG > 0 ? (meal.deliveredG / meal.capG).clamp(0.0, 1.0).toDouble() : 0.0;
    final last = meal.vision.isEmpty ? null : meal.vision.last;
    final statusColor = switch (meal.status) {
      'done' || 'feeding' || 'sending' || 'confirming' => Levels.ok,
      'cancelled' => Levels.off,
      'refused' || 'failed' => Levels.critical,
      _ => Levels.warning,
    };
    return SectionCard(
      icon: Icons.play_circle_outline,
      title: meal.inProgress ? 'Meal in progress' : 'Last meal (${dayTime(meal.createdAt)})',
      trailing: StatusChip(meal.statusLabel, color: statusColor),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('${grams(meal.deliveredG)} of ${grams(meal.capG)} · ${meal.pulses} pulses',
              style: theme.textTheme.titleMedium),
          const SizedBox(height: 6),
          LinearProgressIndicator(value: progress),
          const SizedBox(height: 8),
          if (meal.cameraState == 'down')
            const Text('The camera did not answer: the feeder followed the plan up to the cap.')
          else if (last != null && last.activity != null)
            Text('Fish activity ${number(last.activity!, 2)} (before the meal ${number(last.baseline ?? 0, 2)})'
                ' · ${last.pellets ?? 0} pellets left'),
          if (meal.stopPulse != null)
            Text(meal.camera == 'active'
                ? 'The camera stopped the meal at pulse ${meal.stopPulse} (${grams(meal.stopG ?? 0)}).'
                : 'Camera stop at pulse ${meal.stopPulse} (${grams(meal.stopG ?? 0)}). '
                    'Shadow mode: recorded only.'),
          if (meal.status == 'done') Text('Ended at ${clock(meal.endedAt)}: ${meal.endLabel}.'),
          if (meal.appetiteG != null) Text('Appetite at this meal: ${grams(meal.appetiteG!)}'),
          if ((meal.status == 'refused' || meal.status == 'failed') && meal.commandResult != null)
            Text('Reason: ${meal.commandResult}'),
          if (meal.vision.length >= 2) ...[
            const SizedBox(height: 12),
            Text('Fish activity at each pulse', style: theme.textTheme.titleSmall),
            _ActivityChart(meal: meal),
            Wrap(
              spacing: 16,
              runSpacing: 6,
              children: [
                LegendItem('Activity', color: theme.colorScheme.primary),
                const LegendItem('Before the meal', color: Levels.off, dashed: true),
                if (meal.stopPulse != null) const LegendItem('Camera stop', color: Levels.critical, dashed: true),
              ],
            ),
            Text('Pulses of ${grams(meal.pulseG)}.', style: small),
          ],
        ],
      ),
    );
  }
}

class _ActivityChart extends StatelessWidget {
  const _ActivityChart({required this.meal});

  final Meal meal;

  @override
  Widget build(BuildContext context) {
    final points = [
      for (final v in meal.vision)
        if (v.activity != null) FlSpot(v.pulse.toDouble(), v.activity!),
    ];
    final baseline = meal.vision.first.baseline;
    final stop = meal.stopPulse;
    final lastPulse = math.max(meal.pulses, meal.vision.last.pulse);
    final maxX = math.max(1, lastPulse).toDouble();
    return LineChartBox(
      lines: [ChartLine(points, color: Theme.of(context).colorScheme.primary, dots: true, width: 2)],
      marks: [
        if (baseline != null) ChartMark(baseline, Levels.off),
        if (stop != null) ChartMark(stop.toDouble(), Levels.critical, vertical: true),
      ],
      minX: 0,
      maxX: maxX,
      xStep: math.max(1, (maxX / 5).ceil()).toDouble(),
      xLabel: (x) => 'pulse ${x.round()}',
      yDecimals: 2,
      height: 170,
    );
  }
}

/// Today's planned meals and what happened to each.
class _PlanCard extends StatelessWidget {
  const _PlanCard({required this.slots});

  final List<Slot> slots;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final small = theme.textTheme.bodySmall;
    return SectionCard(
      icon: Icons.schedule,
      title: "Today's plan",
      child: slots.isEmpty
          ? Text('No planned meal in the server settings.', style: small)
          : Column(
              children: [
                for (final slot in slots)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 6),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        SizedBox(width: 56, child: Text(slot.slot, style: theme.textTheme.titleSmall)),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(slot.stateLabel,
                                  style: TextStyle(color: _slotColor(slot.state, theme), fontWeight: FontWeight.w600)),
                              if (slot.decision != null)
                                Text('Gate: ${slot.decision}${slot.capG != null ? ', cap ${grams(slot.capG!)}' : ''}',
                                    style: small),
                              for (final reason in slot.reasons) Text(reason, style: small),
                            ],
                          ),
                        ),
                      ],
                    ),
                  ),
              ],
            ),
    );
  }

  static Color _slotColor(String state, ThemeData theme) => switch (state) {
        'fed' => Levels.ok,
        'due' || 'missed' => Levels.warning,
        'suspended' => Levels.critical,
        'next' => theme.colorScheme.primary,
        _ => Levels.off,
      };
}

/// How much the fish wanted at each meal, judged by the camera.
class _AppetiteCard extends StatelessWidget {
  const _AppetiteCard({required this.appetite, required this.meals});

  final Appetite appetite;
  final List<Meal> meals; // newest first, as the server sends them

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final small = theme.textTheme.bodySmall;
    final done = meals.reversed.where((m) => m.status == 'done').toList(); // oldest first
    final eaten = <FlSpot>[];
    final caps = <FlSpot>[];
    for (var i = 0; i < done.length; i++) {
      final wanted = done[i].appetiteG; // null when the camera could not tell
      if (wanted != null) eaten.add(FlSpot(i.toDouble(), wanted));
      caps.add(FlSpot(i.toDouble(), done[i].capG));
    }
    final lastG = appetite.lastG;
    final averageG = appetite.averageG;
    final change = appetite.changePct;
    return SectionCard(
      icon: Icons.trending_up,
      title: 'Appetite',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (lastG == null)
            Text('No meal judged by the camera yet.', style: small)
          else
            Text('Last meal: ${grams(lastG)}${appetite.byCamera == true ? ' (where the camera said stop)' : ' (the cap: at least this)'}'),
          if (averageG != null)
            Text('Average of the ${appetite.meals} meals before: ${grams(averageG)}'
                '${change == null ? '' : ' (${change > 0 ? '+' : ''}${change.round()} %)'}'),
          if (done.length >= 2) ...[
            const SizedBox(height: 12),
            LineChartBox(
              lines: [
                ChartLine(caps, color: Levels.off, dashed: true, width: 1.5),
                ChartLine(eaten, color: theme.colorScheme.primary, dots: true),
              ],
              minX: 0,
              maxX: (done.length - 1).toDouble(),
              xStep: math.max(1, ((done.length - 1) / 5).ceil()).toDouble(),
              xLabel: (x) {
                final i = x.round();
                return (i >= 0 && i < done.length && done[i].createdAt != null) ? dayMonth(done[i].createdAt!) : '';
              },
              height: 180,
            ),
            Wrap(
              spacing: 16,
              runSpacing: 6,
              children: [
                LegendItem('Appetite (g)', color: theme.colorScheme.primary),
                const LegendItem('Cap (g)', color: Levels.off, dashed: true),
              ],
            ),
            Text('One point per meal, last 7 days.', style: small),
          ],
        ],
      ),
    );
  }
}

/// "How big a meal?" before starting one: a cap between one pulse and the
/// highest cap the gate allows now.
class _CapDialog extends StatefulWidget {
  const _CapDialog({required this.gate, required this.cameraStop});

  final Gate gate;
  final String cameraStop;

  @override
  State<_CapDialog> createState() => _CapDialogState();
}

class _CapDialogState extends State<_CapDialog> {
  late double _cap = widget.gate.capG;

  @override
  Widget build(BuildContext context) {
    final gate = widget.gate;
    final step = gate.pulseG > 0 ? gate.pulseG : 1.0;
    final top = math.max(gate.maxCapG, step);
    final divisions = ((top - step) / step).round();
    final value = _cap.clamp(step, top).toDouble();
    final small = Theme.of(context).textTheme.bodySmall;
    return AlertDialog(
      title: const Text('Start a meal'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('Cap: ${grams(value)}', style: Theme.of(context).textTheme.titleLarge),
          Slider(
            value: value,
            min: step,
            max: top,
            divisions: divisions > 0 ? divisions : null,
            label: grams(value),
            // Rounded to whole pulses: the feeder cannot give half a pulse.
            onChanged: (v) => setState(() => _cap = (v / step).round() * step),
          ),
          Text(
            'Usual cap now: ${grams(gate.capG)}${gate.decision == 'reduce' ? ' (reduced by the gate)' : ''}. '
            'The feeder gives ${grams(step)} per pulse and stops at the cap'
            '${widget.cameraStop == 'active' ? ', or earlier when the camera says the fish stopped eating' : ''}.',
            style: small,
          ),
        ],
      ),
      actions: [
        TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Cancel')),
        FilledButton(onPressed: () => Navigator.of(context).pop(value), child: const Text('Next')),
      ],
    );
  }
}
