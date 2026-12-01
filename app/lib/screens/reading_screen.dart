import 'dart:math' as math;

import 'package:fl_chart/fl_chart.dart';
import 'package:flutter/material.dart';

import '../api/api_client.dart';
import '../api/models.dart';
import '../config.dart';
import '../session.dart';
import '../util/format.dart';
import '../widgets/common.dart';
import '../widgets/line_chart_box.dart';
import '../widgets/polling.dart';

/// The curve of one reading over the last hour, 6 hours or day, with its limits.
/// Opened by tapping a reading on the Live tab.
class ReadingScreen extends StatefulWidget {
  const ReadingScreen({
    super.key,
    required this.session,
    required this.quantity,
    required this.unit,
    this.thresholds,
  });

  final Session session;
  final String quantity;
  final String unit;
  final Thresholds? thresholds;

  @override
  State<ReadingScreen> createState() => _ReadingScreenState();
}

class _ReadingScreenState extends State<ReadingScreen> with Polling<ReadingScreen> {
  int _minutes = 360; // the period shown
  Series? _series;
  String? _error;

  // Distance between two labels of the time axis, for each period.
  static const _steps = {60: 15.0, 360: 60.0, 1440: 240.0};

  @override
  Duration get pollEvery => const Duration(seconds: 10);

  @override
  void initState() {
    super.initState();
    startPolling();
  }

  @override
  Future<void> refresh() async {
    try {
      final series = await widget.session.api.readings(widget.quantity, minutes: _minutes);
      if (!mounted) return;
      setState(() {
        _series = series;
        _error = null;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _error = e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final series = _series;
    final decimals = AppConfig.decimalsOf(widget.quantity);
    // The time axis counts minutes back from now (0 = now). "Now" is the
    // phone's clock, or the last reading if the server's clock is a little ahead.
    var nowS = DateTime.now().millisecondsSinceEpoch / 1000;
    if (series != null && series.points.isNotEmpty) nowS = math.max(nowS, series.points.last.t);
    final points = [
      if (series != null)
        for (final p in series.points) FlSpot((p.t - nowS) / 60, p.value),
    ];
    return Scaffold(
      appBar: AppBar(title: Text(AppConfig.nameOf(widget.quantity))),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          SegmentedButton<int>(
            segments: const [
              ButtonSegment(value: 60, label: Text('1 h')),
              ButtonSegment(value: 360, label: Text('6 h')),
              ButtonSegment(value: 1440, label: Text('24 h')),
            ],
            selected: {_minutes},
            onSelectionChanged: (choice) {
              setState(() => _minutes = choice.first);
              refresh();
            },
          ),
          const SizedBox(height: 16),
          if (_error != null) ErrorText(_error!),
          if (series == null && _error == null) const Text('Loading...'),
          if (series != null)
            LineChartBox(
              lines: [ChartLine(points, color: theme.colorScheme.primary)],
              marks: limitMarks(widget.thresholds),
              minX: -_minutes.toDouble(),
              maxX: 0,
              xStep: _steps[_minutes] ?? 60,
              xLabel: relativeTime,
              yDecimals: decimals,
              height: 280,
            ),
          const SizedBox(height: 12),
          Wrap(
            spacing: 16,
            runSpacing: 6,
            children: [
              LegendItem('Measured${widget.unit.isEmpty ? '' : ' (${widget.unit})'}',
                  color: theme.colorScheme.primary),
              const LegendItem('Warning limit', color: Levels.warning, dashed: true),
              const LegendItem('Critical limit', color: Levels.critical, dashed: true),
            ],
          ),
          const SizedBox(height: 12),
          Text(limitsText(widget.thresholds, widget.unit), style: theme.textTheme.bodySmall),
          if (series != null && series.points.isNotEmpty)
            Text('${series.points.length} points; long periods are averaged by the server.',
                style: theme.textTheme.bodySmall),
        ],
      ),
    );
  }
}
