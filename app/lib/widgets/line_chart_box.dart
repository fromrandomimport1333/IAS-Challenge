import 'dart:math' as math;

import 'package:fl_chart/fl_chart.dart';
import 'package:flutter/material.dart';

/// One line of a chart.
class ChartLine {
  const ChartLine(this.points, {required this.color, this.dashed = false, this.dots = false, this.width = 2.5});

  final List<FlSpot> points;
  final Color color;
  final bool dashed;
  final bool dots;
  final double width;
}

/// A shaded area between two lines: the forecast's likely range.
class ChartBand {
  const ChartBand(this.low, this.high, this.color);

  final List<FlSpot> low;
  final List<FlSpot> high;
  final Color color;
}

/// A straight marker: a limit (horizontal) or a moment such as "now" (vertical).
class ChartMark {
  const ChartMark(this.value, this.color, {this.vertical = false});

  final double value;
  final Color color;
  final bool vertical;
}

/// A line chart with round steps on both axes, drawn with fl_chart.
///
/// The screens give it plain lists of points; this widget does the fl_chart
/// setup once (axes, grid, limits, band, touch labels).
class LineChartBox extends StatelessWidget {
  const LineChartBox({
    super.key,
    required this.lines,
    required this.minX,
    required this.maxX,
    required this.xStep,
    required this.xLabel,
    this.band,
    this.marks = const [],
    this.minY,
    this.maxY,
    this.yDecimals = 1,
    this.height = 220,
  });

  final List<ChartLine> lines;
  final ChartBand? band;
  final List<ChartMark> marks;
  final double minX;
  final double maxX;

  /// Distance between two labels of the x axis.
  final double xStep;

  /// Text of a label of the x axis, and of the time in the touch label.
  final String Function(double x) xLabel;

  /// Fixed y range; computed from the points and limits when null.
  final double? minY;
  final double? maxY;
  final int yDecimals;
  final double height;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final small = TextStyle(fontSize: 11, color: scheme.onSurfaceVariant);
    final shown = lines.where((line) => line.points.isNotEmpty).toList();
    final range = _yRange(shown);
    if (range == null) {
      return SizedBox(height: height, child: Center(child: Text('No data yet', style: small)));
    }
    final (bottom, top, yStep) = range; // a record: three values in one

    final bars = <LineChartBarData>[
      for (final line in shown)
        LineChartBarData(
          spots: line.points,
          color: line.color,
          barWidth: line.width,
          dashArray: line.dashed ? [6, 4] : null,
          dotData: FlDotData(show: line.dots),
          belowBarData: BarAreaData(show: false),
        ),
    ];
    // The band is two invisible lines with the space between them filled.
    final hidden = <int>{};
    final between = <BetweenBarsData>[];
    final b = band;
    if (b != null && b.low.isNotEmpty && b.high.isNotEmpty) {
      final first = bars.length;
      for (final edge in [b.low, b.high]) {
        bars.add(LineChartBarData(
          spots: edge,
          color: Colors.transparent,
          barWidth: 0,
          dotData: FlDotData(show: false),
          belowBarData: BarAreaData(show: false),
        ));
      }
      between.add(BetweenBarsData(fromIndex: first, toIndex: first + 1, color: b.color));
      hidden.addAll([first, first + 1]);
    }

    return SizedBox(
      height: height,
      child: Padding(
        padding: const EdgeInsets.only(top: 8, right: 16),
        child: LineChart(
          LineChartData(
            minX: minX,
            maxX: maxX,
            minY: bottom,
            maxY: top,
            clipData: FlClipData.all(), // a line that leaves the chart is cut at the edge
            lineBarsData: bars,
            betweenBarsData: between,
            extraLinesData: ExtraLinesData(
              horizontalLines: [
                for (final mark in marks)
                  if (!mark.vertical)
                    HorizontalLine(y: mark.value, color: mark.color, strokeWidth: 1.5, dashArray: [6, 4]),
              ],
              verticalLines: [
                for (final mark in marks)
                  if (mark.vertical)
                    VerticalLine(x: mark.value, color: mark.color, strokeWidth: 1.5, dashArray: [3, 3]),
              ],
            ),
            gridData: FlGridData(show: true, drawVerticalLine: false, horizontalInterval: yStep),
            borderData: FlBorderData(show: false),
            titlesData: FlTitlesData(
              topTitles: AxisTitles(sideTitles: SideTitles(showTitles: false)),
              rightTitles: AxisTitles(sideTitles: SideTitles(showTitles: false)),
              leftTitles: AxisTitles(
                sideTitles: SideTitles(
                  showTitles: true,
                  reservedSize: 44,
                  interval: yStep,
                  getTitlesWidget: (value, meta) => _onStep(value, yStep)
                      ? Text(_axisNumber(value, yStep), style: small)
                      : const SizedBox.shrink(),
                ),
              ),
              bottomTitles: AxisTitles(
                sideTitles: SideTitles(
                  showTitles: true,
                  reservedSize: 26,
                  interval: xStep,
                  getTitlesWidget: (value, meta) => _onStep(value, xStep)
                      ? Padding(
                          padding: const EdgeInsets.only(top: 6),
                          child: Text(xLabel(value), style: small),
                        )
                      : const SizedBox.shrink(),
                ),
              ),
            ),
            lineTouchData: LineTouchData(
              touchTooltipData: LineTouchTooltipData(
                getTooltipColor: (_) => const Color(0xFF3B2A57),
                getTooltipItems: (touched) => [
                  for (final spot in touched)
                    hidden.contains(spot.barIndex)
                        ? null // no label for the band's edges
                        : LineTooltipItem(
                            '${xLabel(spot.x)}\n${spot.y.toStringAsFixed(yDecimals)}',
                            const TextStyle(color: Colors.white, fontSize: 12),
                          ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  /// (bottom, top, step) of the y axis, or null when there is nothing to draw.
  (double, double, double)? _yRange(List<ChartLine> shown) {
    final values = <double>[
      for (final line in shown)
        for (final p in line.points) p.y,
      for (final mark in marks)
        if (!mark.vertical) mark.value,
    ];
    if (values.isEmpty && (minY == null || maxY == null)) return null;
    var low = minY ?? values.reduce(math.min);
    var high = maxY ?? values.reduce(math.max);
    if (high - low < 1e-9) {
      // A flat line: give it some room above and below.
      final pad = low.abs() > 1 ? low.abs() * 0.05 : 1.0;
      low -= pad;
      high += pad;
    }
    final step = niceStep((high - low) / 4);
    return ((low / step).floor() * step, (high / step).ceil() * step, step);
  }

  static bool _onStep(double value, double step) {
    final ratio = value / step;
    return (ratio - ratio.round()).abs() < 1e-6;
  }

  static String _axisNumber(double value, double step) {
    final decimals = step >= 1 ? 0 : (step >= 0.1 ? 1 : 2);
    return value.toStringAsFixed(decimals);
  }
}

/// A round step close to [raw]: 1, 2, 2.5 or 5 times a power of ten.
double niceStep(double raw) {
  if (raw <= 0 || raw.isNaN) return 1;
  final power = math.pow(10, (math.log(raw) / math.ln10).floor()).toDouble();
  for (final factor in [1.0, 2.0, 2.5, 5.0, 10.0]) {
    if (raw <= factor * power) return factor * power;
  }
  return 10 * power;
}
