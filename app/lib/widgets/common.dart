import 'package:flutter/material.dart';

import '../api/models.dart';
import '../util/format.dart';
import 'line_chart_box.dart';

/// Colours with a meaning, used the same way on every screen.
class Levels {
  static const ok = Color(0xFF2E7D32); // green
  static const warning = Color(0xFFB26A00); // amber, dark enough to read on white
  static const critical = Color(0xFFC62828); // red
  static const off = Color(0xFF757575); // grey

  /// ok, warning or critical -> its colour.
  static Color of(String? level) => switch (level) {
        'critical' => critical,
        'warning' => warning,
        _ => ok,
      };

  static String label(String? level) => switch (level) {
        'critical' => 'Critical',
        'warning' => 'Warning',
        _ => 'OK',
      };
}

/// A card with an icon and a title on top: one part of a screen.
class SectionCard extends StatelessWidget {
  const SectionCard({super.key, required this.icon, required this.title, required this.child, this.trailing});

  final IconData icon;
  final String title;
  final Widget child;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Icon(icon, size: 20, color: theme.colorScheme.primary),
                const SizedBox(width: 8),
                Expanded(child: Text(title, style: theme.textTheme.titleMedium)),
                if (trailing != null) trailing!, // shown only when there is one
              ],
            ),
            const SizedBox(height: 12),
            child,
          ],
        ),
      ),
    );
  }
}

/// A small coloured label, like "Critical" or "Node online".
class StatusChip extends StatelessWidget {
  const StatusChip(this.text, {super.key, required this.color, this.icon});

  final String text;
  final Color color;
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: color.withValues(alpha: 0.5)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (icon != null) ...[Icon(icon, size: 14, color: color), const SizedBox(width: 4)],
          Text(text, style: TextStyle(color: color, fontWeight: FontWeight.w600, fontSize: 12)),
        ],
      ),
    );
  }
}

/// A line of text in the error colour, for "cannot reach the server" and the like.
class ErrorText extends StatelessWidget {
  const ErrorText(this.text, {super.key});

  final String text;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Text(text, style: TextStyle(color: scheme.error)),
    );
  }
}

/// A line of the legend under a chart.
class LegendItem extends StatelessWidget {
  const LegendItem(this.text, {super.key, required this.color, this.dashed = false, this.area = false});

  final String text;
  final Color color;
  final bool dashed;
  final bool area;

  @override
  Widget build(BuildContext context) {
    final style = Theme.of(context).textTheme.bodySmall;
    final Widget sample;
    if (area) {
      sample = Container(width: 18, height: 10, color: color);
    } else if (dashed) {
      sample = Row(mainAxisSize: MainAxisSize.min, children: [
        for (var i = 0; i < 3; i++)
          Container(width: 4, height: 2.5, margin: const EdgeInsets.only(right: 3), color: color),
      ]);
    } else {
      sample = Container(width: 18, height: 2.5, color: color);
    }
    return Row(mainAxisSize: MainAxisSize.min, children: [sample, const SizedBox(width: 6), Text(text, style: style)]);
  }
}

/// "Warning below 80 % · critical below 60 %", from a reading's limits.
String limitsText(Thresholds? t, String unit) {
  if (t == null) return 'No limits set';
  String side(double? low, double? high) {
    final parts = [if (low != null) 'below ${compact(low)}', if (high != null) 'above ${compact(high)}'];
    if (parts.isEmpty) return '';
    return '${parts.join(' or ')}${unit.isEmpty ? '' : ' $unit'}';
  }

  final warning = side(t.lowWarning, t.highWarning);
  final critical = side(t.lowCritical, t.highCritical);
  return [if (warning.isNotEmpty) 'Warning $warning', if (critical.isNotEmpty) 'critical $critical'].join(' · ');
}

/// The limits as dashed lines on a chart: amber for warning, red for critical.
List<ChartMark> limitMarks(Thresholds? t) {
  if (t == null) return const [];
  return [
    for (final value in [t.lowWarning, t.highWarning])
      if (value != null) ChartMark(value, Levels.warning),
    for (final value in [t.lowCritical, t.highCritical])
      if (value != null) ChartMark(value, Levels.critical),
  ];
}

/// The node's mode, in words.
String modeLabel(String? mode) {
  if (mode == null) return 'Mode not reported';
  return const {
        'auto': 'Automatic',
        'manual': 'Manual override',
        'maintenance': 'Maintenance',
        'safe': 'Safe state',
      }[mode] ??
      mode;
}
