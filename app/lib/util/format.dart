// Small functions that turn numbers and times into the text shown on screen.
// They are kept here so every screen writes "14:05" or "3 min ago" the same way.

String _two(int n) => n.toString().padLeft(2, '0');

/// 14:05
String clock(DateTime? time) => time == null ? '-' : '${_two(time.hour)}:${_two(time.minute)}';

/// 14:05:09
String clockSeconds(DateTime? time) =>
    time == null ? '-' : '${clock(time)}:${_two(time.second)}';

/// 25/11
String dayMonth(DateTime time) => '${time.day}/${time.month}';

/// "14:05" today, "24/11 14:05" another day.
String dayTime(DateTime? time) {
  if (time == null) return '-';
  final now = DateTime.now();
  final today = time.year == now.year && time.month == now.month && time.day == now.day;
  return today ? clock(time) : '${dayMonth(time)} ${clock(time)}';
}

/// "12 s ago", "3 min ago", "2 h ago", or the date for older times.
String ago(DateTime? time, DateTime now) {
  if (time == null) return 'never';
  final seconds = now.difference(time).inSeconds;
  if (seconds < 0) return 'just now'; // the phone's clock is a little behind the server's
  if (seconds < 60) return '$seconds s ago';
  if (seconds < 3600) return '${seconds ~/ 60} min ago';
  if (seconds < 86400) return '${seconds ~/ 3600} h ago';
  return 'on ${dayMonth(time)} at ${clock(time)}';
}

/// 1800 -> "30 min", 3600 -> "1 h", 45 -> "45 s".
String durationText(int seconds) {
  if (seconds >= 3600 && seconds % 3600 == 0) return '${seconds ~/ 3600} h';
  if (seconds >= 60 && seconds % 60 == 0) return '${seconds ~/ 60} min';
  return '$seconds s';
}

/// 12.4 -> "about 12 min", 95 -> "about 1 h 35 min".
String minutesText(double minutes) {
  final m = minutes.round();
  if (m < 60) return 'about $m min';
  final h = m ~/ 60;
  final rest = m % 60;
  return rest == 0 ? 'about $h h' : 'about $h h $rest min';
}

/// A number with a fixed number of decimals: 72.0, 8.02.
String number(double value, [int decimals = 1]) => value.toStringAsFixed(decimals);

/// A number and its unit: "72.0 %", "21.4 °C", "8.02" (no unit).
String withUnit(double? value, String unit, [int decimals = 1]) {
  if (value == null) return '-';
  final text = number(value, decimals);
  return unit.isEmpty ? text : '$text $unit';
}

/// No useless ".0": 80.0 -> "80", 7.5 -> "7.5". For limits typed in the settings.
String compact(double value) =>
    value == value.roundToDouble() ? value.round().toString() : value.toString();

/// Grams, whole when they are: 50 -> "50 g", 12.5 -> "12.5 g".
String grams(double value) =>
    value == value.roundToDouble() ? '${value.round()} g' : '${value.toStringAsFixed(1)} g';

/// Minutes from now, for the time axis of the charts: -120 -> "-2 h", 0 -> "now".
String relativeTime(double minutes) {
  final m = minutes.round();
  if (m == 0) return 'now';
  final sign = m < 0 ? '-' : '+';
  final size = m.abs();
  if (size % 60 == 0) return '$sign${size ~/ 60} h';
  if (size > 60) return '$sign${size ~/ 60} h ${size % 60} min';
  return '$sign$size min';
}
