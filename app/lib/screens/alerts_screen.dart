import 'package:flutter/material.dart';

import '../api/api_client.dart';
import '../api/models.dart';
import '../config.dart';
import '../session.dart';
import '../util/format.dart';
import '../widgets/common.dart';
import '../widgets/polling.dart';

/// The alerts screen, opened from the bell or the red banner on any tab.
///
/// Anyone logged in can acknowledge an alert (it stops the escalation of a
/// critical alert after 3 min). Operators can also record its real cause,
/// which labels the incident for the dataset (report: real, false, sensor
/// fault, actuator fault).
class AlertsScreen extends StatefulWidget {
  const AlertsScreen({super.key, required this.session});

  final Session session;

  @override
  State<AlertsScreen> createState() => _AlertsScreenState();
}

class _AlertsScreenState extends State<AlertsScreen> with Polling<AlertsScreen> {
  List<AlertItem>? _alerts;
  String? _error;

  @override
  Duration get pollEvery => AppConfig.refreshEvery;

  @override
  void initState() {
    super.initState();
    startPolling();
  }

  @override
  Future<void> refresh() async {
    try {
      final alerts = await widget.session.api.alerts();
      if (!mounted) return;
      setState(() {
        _alerts = alerts;
        _error = null;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _error = e.message);
    }
  }

  Future<void> _acknowledge(AlertItem alert) async {
    final messenger = ScaffoldMessenger.of(context);
    try {
      await widget.session.api.acknowledge(alert.id);
      messenger.showSnackBar(const SnackBar(content: Text('Acknowledged.')));
    } on ApiException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.message)));
    }
    await refresh();
  }

  Future<void> _recordCause(AlertItem alert) async {
    final cause = await showDialog<String>(
      context: context,
      builder: (context) => SimpleDialog(
        title: const Text('What caused it?'),
        children: [
          for (final entry in alertCauses.entries)
            SimpleDialogOption(
              onPressed: () => Navigator.of(context).pop(entry.key),
              child: Text(entry.value),
            ),
        ],
      ),
    );
    if (cause == null || !mounted) return;
    final messenger = ScaffoldMessenger.of(context);
    try {
      await widget.session.api.setCause(alert.id, cause);
      messenger.showSnackBar(SnackBar(content: Text('Cause recorded: ${alertCauses[cause]}.')));
    } on ApiException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.message)));
    }
    await refresh();
  }

  @override
  Widget build(BuildContext context) {
    final alerts = _alerts;
    final small = Theme.of(context).textTheme.bodySmall;
    final canRecordCause = widget.session.user.isOperator;
    // Active alerts: critical ones first, then the newest.
    final active = [...?alerts?.where((a) => a.active)]
      ..sort((a, b) => a.isCritical != b.isCritical ? (a.isCritical ? -1 : 1) : b.id.compareTo(a.id));
    final past = [...?alerts?.where((a) => !a.active)];
    return Scaffold(
      // Its own AppBar shows a Back arrow by itself, since this screen was pushed on top.
      appBar: AppBar(title: const Text('Alerts')),
      body: RefreshIndicator(
        onRefresh: refresh,
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            if (_error != null) ErrorText(_error!),
            if (alerts == null && _error == null) const Text('Loading...'),
            if (alerts != null) ...[
              _Heading('Active (${active.length})'),
              if (active.isEmpty) Text('No active alert.', style: small),
              for (final alert in active)
                _AlertCard(
                  alert: alert,
                  onAcknowledge: alert.acknowledgedAt == null ? () => _acknowledge(alert) : null,
                  onCause: canRecordCause ? () => _recordCause(alert) : null,
                ),
              const SizedBox(height: 8),
              const _Heading('Past'),
              if (past.isEmpty) Text('No past alert yet.', style: small),
              for (final alert in past)
                _AlertCard(alert: alert, onCause: canRecordCause ? () => _recordCause(alert) : null),
              const SizedBox(height: 16),
              Text(
                'Alerts also go out by Telegram from the server. Push notifications on the '
                'phone are planned for the MVP.',
                style: small,
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _Heading extends StatelessWidget {
  const _Heading(this.text);

  final String text;

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(bottom: 8, top: 4),
        child: Text(text, style: Theme.of(context).textTheme.titleMedium),
      );
}

class _AlertCard extends StatelessWidget {
  const _AlertCard({required this.alert, this.onAcknowledge, this.onCause});

  final AlertItem alert;

  /// null hides the button (already acknowledged, or a past alert).
  final VoidCallback? onAcknowledge;

  /// null hides the button (only operators record causes).
  final VoidCallback? onCause;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final color = Levels.of(alert.level);
    final details = [
      'Opened ${dayTime(alert.openedAt)}',
      if (alert.raisedAt != null) 'critical since ${dayTime(alert.raisedAt)}',
      if (alert.acknowledgedAt != null)
        'acknowledged${alert.acknowledgedBy == null ? '' : ' by ${alert.acknowledgedBy}'} at ${dayTime(alert.acknowledgedAt)}',
      if (alert.escalatedAt != null) 'escalated at ${dayTime(alert.escalatedAt)}',
      if (alert.clearedAt != null) 'cleared at ${dayTime(alert.clearedAt)}',
      if (alert.cause != null)
        'cause: ${alertCauses[alert.cause] ?? alert.cause}${alert.causeBy == null ? '' : ' (${alert.causeBy})'}',
    ];
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 12, 14, 6),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(alert.isCritical ? Icons.error : Icons.warning, color: alert.active ? color : Levels.off),
                const SizedBox(width: 8),
                Expanded(child: Text(alert.kindLabel, style: theme.textTheme.labelLarge)),
                StatusChip(alert.active ? Levels.label(alert.level) : 'Cleared',
                    color: alert.active ? color : Levels.off),
              ],
            ),
            const SizedBox(height: 6),
            Text(alert.message),
            const SizedBox(height: 6),
            Text(details.join(' · '), style: theme.textTheme.bodySmall),
            if (onAcknowledge != null || onCause != null)
              Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  if (onCause != null)
                    TextButton(onPressed: onCause, child: Text(alert.cause == null ? 'Record cause' : 'Change cause')),
                  if (onAcknowledge != null) FilledButton(onPressed: onAcknowledge, child: const Text('Acknowledge')),
                ],
              )
            else
              const SizedBox(height: 6),
          ],
        ),
      ),
    );
  }
}
