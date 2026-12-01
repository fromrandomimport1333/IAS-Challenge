import 'package:flutter/material.dart';

import '../api/models.dart';
import '../util/format.dart';
import 'common.dart';

/// One reading of the Live tab: its value in the colour of its level, its
/// limits, and how much it moved in the last 10 minutes. Tap it for the curve.
class ValueCard extends StatelessWidget {
  const ValueCard({super.key, required this.name, required this.reading, required this.decimals, this.onTap});

  final String name;

  /// null: the node has not sent this reading yet.
  final Reading? reading;
  final int decimals;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final r = reading;
    final color = r == null ? theme.colorScheme.outlineVariant : Levels.of(r.level);
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      clipBehavior: Clip.antiAlias, // keeps the tap ripple inside the rounded corners
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(12, 12, 8, 12),
          child: Row(
            children: [
              // A coloured bar: the level is seen before the number is read.
              Container(
                width: 6,
                height: 60,
                decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(3)),
              ),
              const SizedBox(width: 14),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(name, style: theme.textTheme.titleSmall),
                    const SizedBox(height: 2),
                    Text(
                      r == null ? 'No reading yet' : withUnit(r.value, r.unit, decimals),
                      style: theme.textTheme.headlineSmall?.copyWith(
                        fontWeight: FontWeight.w700,
                        color: r == null ? theme.colorScheme.onSurfaceVariant : color,
                      ),
                    ),
                    if (r != null) Text(limitsText(r.thresholds, r.unit), style: theme.textTheme.bodySmall),
                  ],
                ),
              ),
              if (r != null)
                Column(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    StatusChip(Levels.label(r.level), color: color),
                    const SizedBox(height: 8),
                    _Trend(change: r.change10min, unit: r.unit, decimals: decimals),
                  ],
                ),
              if (onTap != null) Icon(Icons.chevron_right, color: theme.colorScheme.onSurfaceVariant),
            ],
          ),
        ),
      ),
    );
  }
}

class _Trend extends StatelessWidget {
  const _Trend({required this.change, required this.unit, required this.decimals});

  final double? change;
  final String unit;
  final int decimals;

  @override
  Widget build(BuildContext context) {
    final style = Theme.of(context).textTheme.bodySmall;
    final c = change;
    if (c == null) return Text('no 10 min trend yet', style: style);
    // A change smaller than the last decimal shown is "steady".
    final steady = c.abs() < 0.5 / _power(decimals);
    final icon = steady ? Icons.trending_flat : (c > 0 ? Icons.trending_up : Icons.trending_down);
    final text = steady ? 'steady' : '${c > 0 ? '+' : ''}${number(c, decimals)}${unit.isEmpty ? '' : ' $unit'}';
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(icon, size: 16, color: style?.color),
        const SizedBox(width: 4),
        Text(steady ? text : '$text / 10 min', style: style),
      ],
    );
  }

  static double _power(int decimals) {
    var p = 1.0;
    for (var i = 0; i < decimals; i++) {
      p *= 10;
    }
    return p;
  }
}
