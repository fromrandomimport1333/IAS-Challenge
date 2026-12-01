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

/// Forecast tab: DO or temperature for the last hours and the next ones, and
/// the headline the report asks for: the time left before the critical limit.
class ForecastTab extends StatefulWidget {
  const ForecastTab({super.key, required this.session, required this.active});

  final Session session;
  final bool active;

  @override
  State<ForecastTab> createState() => _ForecastTabState();
}

class _ForecastTabState extends State<ForecastTab> with Polling<ForecastTab> {
  String _quantity = AppConfig.forecastReadings.first;
  Forecast? _forecast;
  String? _error;

  @override
  Duration get pollEvery => AppConfig.forecastEvery;

  @override
  void initState() {
    super.initState();
    if (widget.active) startPolling();
  }

  @override
  void didUpdateWidget(covariant ForecastTab oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.active && !oldWidget.active) startPolling();
    if (!widget.active && oldWidget.active) stopPolling();
  }

  @override
  Future<void> refresh() async {
    final quantity = _quantity;
    try {
      final forecast = await widget.session.api.forecast(quantity);
      // The user may have picked the other reading while we waited: drop this answer.
      if (!mounted || quantity != _quantity) return;
      setState(() {
        _forecast = forecast;
        _error = null;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _error = e.message);
    }
  }

  void _choose(String quantity) {
    setState(() {
      _quantity = quantity;
      _forecast = null;
    });
    refresh();
  }

  @override
  Widget build(BuildContext context) {
    final forecast = _forecast;
    final name = AppConfig.nameOf(_quantity);
    return RefreshIndicator(
      onRefresh: refresh,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          SegmentedButton<String>(
            segments: [
              for (final quantity in AppConfig.forecastReadings)
                ButtonSegment(value: quantity, label: Text(AppConfig.shortNames[quantity] ?? AppConfig.nameOf(quantity))),
            ],
            selected: {_quantity},
            onSelectionChanged: (choice) => _choose(choice.first),
          ),
          const SizedBox(height: 16),
          if (_error != null) ErrorText(_error!),
          if (forecast == null && _error == null) const Text('Loading...'),
          if (forecast != null) ...[
            _Headline(forecast: forecast),
            SectionCard(
              icon: Icons.show_chart,
              title: '$name: last ${forecast.horizonH} h and next ${forecast.horizonH} h',
              child: _ForecastChart(forecast: forecast),
            ),
            _About(forecast: forecast),
          ],
        ],
      ),
    );
  }
}

/// The big answer at the top: how long before the critical limit.
class _Headline extends StatelessWidget {
  const _Headline({required this.forecast});

  final Forecast forecast;

  @override
  Widget build(BuildContext context) {
    final f = forecast;
    final theme = Theme.of(context);
    final decimals = AppConfig.decimalsOf(f.quantity);
    final now = withUnit(f.nowValue, f.unit, decimals);
    final crossing = f.crossing;
    final String title;
    final String detail;
    final Color color;
    if (f.nowLevel == 'critical') {
      title = 'Critical now';
      detail = 'Now $now, past the critical limit.';
      color = Levels.critical;
    } else if (f.points.isEmpty) {
      title = 'No forecast';
      detail = f.note ?? 'No forecast yet.';
      color = Levels.off;
    } else if (crossing == null) {
      title = 'No limit reached in the next ${f.horizonH} h';
      detail = 'Now $now.';
      color = Levels.ok;
    } else {
      final when = crossing.inMin < 1 ? 'in less than 1 min' : 'in ${minutesText(crossing.inMin)}';
      title = '${crossing.level == 'critical' ? 'Critical' : 'Warning'} limit $when';
      final at = crossing.at == null ? '' : ' at about ${clock(crossing.at)}';
      detail = 'The forecast goes ${crossing.side} ${withUnit(crossing.limit, f.unit, decimals)}$at. Now $now.';
      color = Levels.of(crossing.level);
    }
    return Card(
      color: color.withValues(alpha: 0.10),
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Row(
          children: [
            Icon(crossing == null && f.nowLevel != 'critical' ? Icons.check_circle : Icons.timer, color: color, size: 36),
            const SizedBox(width: 16),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title, style: theme.textTheme.titleLarge?.copyWith(color: color, fontWeight: FontWeight.w700)),
                  const SizedBox(height: 4),
                  Text(detail),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Measured (solid), forecast (dashed), likely range (shaded), limits (dashed).
class _ForecastChart extends StatelessWidget {
  const _ForecastChart({required this.forecast});

  final Forecast forecast;

  @override
  Widget build(BuildContext context) {
    final f = forecast;
    final color = Theme.of(context).colorScheme.primary;
    final nowS = f.generatedAt;
    double x(double t) => (t - nowS) / 60; // minutes from now
    final measured = [for (final p in f.history) FlSpot(x(p.t), p.value)];
    final ahead = [
      // Starts at the last measured value, so the two lines join.
      if (f.history.isNotEmpty) FlSpot(x(f.history.last.t), f.history.last.value),
      for (final p in f.points) FlSpot(x(p.t), p.mean),
    ];
    final low = [for (final p in f.points) FlSpot(x(p.t), p.low)];
    final high = [for (final p in f.points) FlSpot(x(p.t), p.high)];
    final range = _yRange(f);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        LineChartBox(
          lines: [ChartLine(measured, color: color), ChartLine(ahead, color: color, dashed: true)],
          band: ChartBand(low, high, color.withValues(alpha: 0.15)),
          marks: [...limitMarks(f.thresholds), const ChartMark(0, Levels.off, vertical: true)],
          minX: -f.horizonH * 60.0,
          maxX: f.horizonH * 60.0,
          xStep: 120,
          xLabel: relativeTime,
          minY: range?.$1,
          maxY: range?.$2,
          yDecimals: AppConfig.decimalsOf(f.quantity),
          height: 260,
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 16,
          runSpacing: 6,
          children: [
            LegendItem('Measured', color: color),
            LegendItem('Forecast', color: color, dashed: true),
            LegendItem('Likely range', color: color.withValues(alpha: 0.25), area: true),
            const LegendItem('Warning limit', color: Levels.warning, dashed: true),
            const LegendItem('Critical limit', color: Levels.critical, dashed: true),
          ],
        ),
      ],
    );
  }

  /// The y range is set by the measured values and the limits. A forecast that
  /// runs far away is cut at the edge instead of squashing the measured part.
  static (double, double)? _yRange(Forecast f) {
    final t = f.thresholds;
    final base = [
      for (final p in f.history) p.value,
      if (f.nowValue != null) f.nowValue!,
      if (t != null)
        for (final limit in [t.lowCritical, t.lowWarning, t.highWarning, t.highCritical])
          if (limit != null) limit,
    ];
    if (base.isEmpty) return null;
    final baseLow = base.reduce(math.min);
    final baseHigh = base.reduce(math.max);
    final span = math.max(baseHigh - baseLow, baseHigh.abs() * 0.05 + 0.5);
    var low = baseLow;
    var high = baseHigh;
    for (final p in f.points) {
      low = math.min(low, math.max(p.mean, baseLow - span));
      high = math.max(high, math.min(p.mean, baseHigh + span));
    }
    if (baseLow >= 0) low = math.max(low, 0); // DO and temperature are never negative here
    return (low, high);
  }
}

/// Which model made the forecast, when, and how to read it.
class _About extends StatelessWidget {
  const _About({required this.forecast});

  final Forecast forecast;

  @override
  Widget build(BuildContext context) {
    final f = forecast;
    final small = Theme.of(context).textTheme.bodySmall;
    final computed = DateTime.fromMillisecondsSinceEpoch((f.generatedAt * 1000).round());
    final model = f.model == 'trend'
        ? 'Trend baseline: a straight line through the recent readings. The team\'s forecast '
            'model plugs into the server in its place.'
        : 'Model: ${f.model}.';
    return SectionCard(
      icon: Icons.info_outline,
      title: 'About this forecast',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(model, style: small),
          const SizedBox(height: 4),
          Text('Computed at ${clockSeconds(computed)}; the server recomputes it every minute.', style: small),
          if (f.note != null && f.points.isNotEmpty) Text(f.note!, style: small),
          const SizedBox(height: 4),
          Text(
            'The time left is when the forecast line first crosses a limit. The shaded '
            'area is where the value is likely to be (95 %).',
            style: small,
          ),
        ],
      ),
    );
  }
}
