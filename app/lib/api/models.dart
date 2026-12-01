// What the server sends, turned into Dart classes.
//
// jsonDecode gives maps and lists. These classes read them once, so the
// screens use names (tank.readings['do_pct']?.value) instead of raw map keys,
// and a change in the API is fixed here only. API.md, in the server folder,
// describes every field.

double? _num(Object? v) => v is num ? v.toDouble() : null;
int? _int(Object? v) => v is num ? v.toInt() : null;
String? _str(Object? v) => v is String ? v : null;

/// The server's times are Unix seconds (UTC); DateTime shows them in local time.
DateTime? _time(Object? v) => v is num ? DateTime.fromMillisecondsSinceEpoch((v * 1000).round()) : null;

Map<String, dynamic> _map(Object? v) => v is Map<String, dynamic> ? v : const <String, dynamic>{};

List<Map<String, dynamic>> _maps(Object? v) =>
    v is List ? v.whereType<Map<String, dynamic>>().toList() : const <Map<String, dynamic>>[];

List<String> _strings(Object? v) => v is List ? v.whereType<String>().toList() : const <String>[];

/// A [time, value] pair; t is in Unix seconds, handy for chart arithmetic.
class TimePoint {
  const TimePoint(this.t, this.value);

  final double t;
  final double value;

  static List<TimePoint> listFrom(Object? v) => [
        if (v is List)
          for (final p in v)
            if (p is List && p.length >= 2 && p[0] is num && p[1] is num)
              TimePoint((p[0] as num).toDouble(), (p[1] as num).toDouble()),
      ];
}

// Session

class User {
  const User({required this.id, required this.email, required this.name, required this.role});

  factory User.fromJson(Map<String, dynamic> j) => User(
        id: _int(j['id']) ?? 0,
        email: _str(j['email']) ?? '',
        name: _str(j['name']) ?? '',
        role: _str(j['role']) ?? 'viewer',
      );

  final int id;
  final String email;
  final String name;
  final String role;

  /// Operators can send commands; viewers only look.
  bool get isOperator => role == 'operator';
}

// The tank (GET /api/tank)

class Thresholds {
  const Thresholds({this.lowWarning, this.highWarning, this.lowCritical, this.highCritical});

  factory Thresholds.fromJson(Map<String, dynamic> j) => Thresholds(
        lowWarning: _num(j['low_warning']),
        highWarning: _num(j['high_warning']),
        lowCritical: _num(j['low_critical']),
        highCritical: _num(j['high_critical']),
      );

  static Thresholds? from(Object? v) => v is Map<String, dynamic> ? Thresholds.fromJson(v) : null;

  final double? lowWarning;
  final double? highWarning;
  final double? lowCritical;
  final double? highCritical;
}

class Reading {
  const Reading({
    required this.quantity,
    required this.value,
    required this.unit,
    required this.level,
    this.time,
    this.thresholds,
    this.change10min,
  });

  factory Reading.fromJson(String quantity, Map<String, dynamic> j) => Reading(
        quantity: quantity,
        value: _num(j['value']) ?? 0,
        unit: _str(j['unit']) ?? '',
        level: _str(j['level']) ?? 'ok',
        time: _time(j['ts']),
        thresholds: Thresholds.from(j['thresholds']),
        change10min: _num(j['change_10min']),
      );

  final String quantity;
  final double value;
  final String unit;

  /// ok, warning or critical.
  final String level;
  final DateTime? time;
  final Thresholds? thresholds;

  /// How much it moved in the last 10 minutes (null: no reading from then).
  final double? change10min;
}

class AlertItem {
  const AlertItem({
    required this.id,
    required this.kind,
    required this.level,
    required this.message,
    required this.active,
    this.quantity,
    this.openedAt,
    this.raisedAt,
    this.acknowledgedAt,
    this.acknowledgedBy,
    this.escalatedAt,
    this.clearedAt,
    this.cause,
    this.causeBy,
  });

  factory AlertItem.fromJson(Map<String, dynamic> j) => AlertItem(
        id: _int(j['id']) ?? 0,
        kind: _str(j['kind']) ?? '',
        level: _str(j['level']) ?? 'warning',
        message: _str(j['message']) ?? '',
        active: j['active'] == true,
        quantity: _str(j['quantity']),
        openedAt: _time(j['opened_at']),
        raisedAt: _time(j['raised_at']),
        acknowledgedAt: _time(j['acknowledged_at']),
        acknowledgedBy: _str(j['acknowledged_by']),
        escalatedAt: _time(j['escalated_at']),
        clearedAt: _time(j['cleared_at']),
        cause: _str(j['cause']),
        causeBy: _str(j['cause_by']),
      );

  final int id;
  final String kind;
  final String level;
  final String message;
  final bool active;
  final String? quantity;
  final DateTime? openedAt;
  final DateTime? raisedAt;
  final DateTime? acknowledgedAt;
  final String? acknowledgedBy;
  final DateTime? escalatedAt;
  final DateTime? clearedAt;
  final String? cause;
  final String? causeBy;

  bool get isCritical => level == 'critical';

  String get kindLabel => const {
        'threshold': 'Reading out of range',
        'forecast': 'Forecast',
        'node_offline': 'Node offline',
        'broker_offline': 'No link to the broker',
        'sensor_fault': 'Sensor fault',
        'actuator_fault': 'Actuator fault',
        'appetite': 'Appetite',
      }[kind] ??
      kind;
}

/// The causes an operator can record (report: incidents are labelled).
const alertCauses = {
  'real': 'Real incident',
  'false': 'False alarm',
  'sensor_fault': 'Sensor fault',
  'actuator_fault': 'Actuator fault',
};

class NodeState {
  const NodeState({
    required this.online,
    required this.state,
    required this.status,
    this.lastSeen,
    this.firmware,
  });

  factory NodeState.fromJson(Map<String, dynamic> j) {
    final online = j['online'] == true;
    return NodeState(
      online: online,
      // A server older than this app sends no "state": fall back on "online".
      state: _str(j['state']) ?? (online ? 'online' : 'offline'),
      status: _str(j['status']) ?? 'unknown',
      lastSeen: _time(j['last_seen']),
      firmware: _str(_map(j['info'])['fw']),
    );
  }

  final bool online;

  /// What the server can say about the node: online, waiting (just started or
  /// reconnected, not heard yet), silent (no data for 3 min), offline (the node
  /// or its Last Will said so) or no_broker (the server cannot reach the broker,
  /// so it cannot know).
  final String state;

  /// The node's last status message. It goes stale when the broker is away:
  /// show [state] instead.
  final String status;
  final DateTime? lastSeen;
  final String? firmware;
}

class TankSummary {
  const TankSummary({
    required this.tankName,
    required this.node,
    required this.readings,
    required this.actuators,
    required this.labels,
    required this.activeAlerts,
    required this.criticalAlerts,
    this.mode,
    this.serverTime,
    this.brokerSince,
  });

  factory TankSummary.fromJson(Map<String, dynamic> j) {
    final readings = _map(j['readings']);
    return TankSummary(
      tankName: _str(_map(j['tank'])['name']) ?? 'Tank',
      node: NodeState.fromJson(_map(j['node'])),
      brokerSince: _time(_map(j['broker'])['since']),
      readings: {
        for (final entry in readings.entries)
          if (entry.value is Map<String, dynamic>) entry.key: Reading.fromJson(entry.key, entry.value),
      },
      actuators: {
        for (final entry in _map(j['actuators']).entries)
          if (entry.value is bool) entry.key: entry.value as bool,
      },
      labels: {
        for (final entry in _map(j['labels']).entries)
          if (entry.value is String) entry.key: entry.value as String,
      },
      activeAlerts: _int(j['active_alerts']) ?? 0,
      criticalAlerts: [for (final a in _maps(j['critical_alerts'])) AlertItem.fromJson(a)],
      mode: _str(j['mode']),
      serverTime: _time(j['server_time']),
    );
  }

  final String tankName;
  final NodeState node;
  final Map<String, Reading> readings;

  /// Every actuator the node reports, on (true) or off (false).
  final Map<String, bool> actuators;
  final Map<String, String> labels;
  final int activeAlerts;

  /// Active critical alerts, newest first, for the red banner.
  final List<AlertItem> criticalAlerts;

  /// The node's mode: auto, manual, maintenance, safe... (null until reported).
  final String? mode;
  final DateTime? serverTime;

  /// When the server's link to the broker last went up or down (null from an
  /// older server).
  final DateTime? brokerSince;

  String label(String actuator) => labels[actuator] ?? actuator;
}

// Commands and overrides

class Command {
  const Command({
    required this.id,
    required this.actuator,
    required this.label,
    required this.action,
    required this.summary,
    required this.status,
    this.durationS,
    this.params = const {},
    this.result,
    this.user,
    this.createdAt,
    this.confirmBefore,
    this.sentAt,
    this.closedAt,
  });

  factory Command.fromJson(Map<String, dynamic> j) => Command(
        id: _str(j['id']) ?? '',
        actuator: _str(j['actuator']) ?? '',
        label: _str(j['label']) ?? '',
        action: _str(j['action']) ?? '',
        summary: _str(j['summary']) ?? '',
        status: _str(j['status']) ?? '',
        durationS: _int(j['duration_s']),
        params: _map(j['params']),
        result: _str(j['result']),
        user: _str(j['user']),
        createdAt: _time(j['created_at']),
        confirmBefore: _time(j['confirm_before']),
        sentAt: _time(j['sent_at']),
        closedAt: _time(j['closed_at']),
      );

  final String id;
  final String actuator;
  final String label;

  /// open (on), close (off), meal or stop.
  final String action;
  final String summary;

  /// pending_confirmation, cancelled, expired, sent, executed, refused, no_ack, failed.
  final String status;
  final int? durationS;
  final Map<String, dynamic> params;
  final String? result;
  final String? user;
  final DateTime? createdAt;
  final DateTime? confirmBefore;
  final DateTime? sentAt;
  final DateTime? closedAt;

  /// How long the server waits for the confirmation.
  int get secondsToConfirm {
    final from = createdAt;
    final to = confirmBefore;
    return (from == null || to == null) ? 60 : to.difference(from).inSeconds;
  }

  /// One sentence on what happened, for the message after confirming.
  String get outcome {
    switch (status) {
      case 'executed':
        return 'Done: $summary${result == null ? '' : ' ($result)'}.';
      case 'refused':
        return 'Refused by the node: ${result ?? 'no reason given'}.';
      case 'no_ack':
        return 'No answer from the node. Check the tank.';
      case 'failed':
        return result == 'broker_unreachable'
            ? 'Not sent: the server cannot reach the broker.'
            : 'Not sent: ${result ?? 'unknown reason'}.';
      default:
        return '$summary: $status.';
    }
  }
}

class ActuatorControl {
  const ActuatorControl({required this.name, required this.label, this.on, this.overrideUntil, this.lastCommand});

  factory ActuatorControl.fromJson(Map<String, dynamic> j) => ActuatorControl(
        name: _str(j['name']) ?? '',
        label: _str(j['label']) ?? '',
        on: j['on'] is bool ? j['on'] as bool : null,
        overrideUntil: _time(j['override_until']),
        lastCommand: j['last_command'] is Map<String, dynamic> ? Command.fromJson(j['last_command']) : null,
      );

  final String name;
  final String label;

  /// On or off as the node last reported it (null: not reported yet).
  final bool? on;

  /// End of the manual override in progress (null: the node regulates by itself).
  final DateTime? overrideUntil;
  final Command? lastCommand;
}

class Controls {
  const Controls({required this.actuators, required this.maxDurationS, this.mode});

  factory Controls.fromJson(Map<String, dynamic> j) => Controls(
        actuators: [for (final a in _maps(j['actuators'])) ActuatorControl.fromJson(a)],
        maxDurationS: _int(j['max_duration_s']) ?? 600,
        mode: _str(j['mode']),
      );

  final List<ActuatorControl> actuators;
  final int maxDurationS;
  final String? mode;
}

// Curves and forecasts

class Series {
  const Series({required this.quantity, required this.unit, required this.points});

  factory Series.fromJson(Map<String, dynamic> j) => Series(
        quantity: _str(j['quantity']) ?? '',
        unit: _str(j['unit']) ?? '',
        points: TimePoint.listFrom(j['points']),
      );

  final String quantity;
  final String unit;
  final List<TimePoint> points;
}

class ForecastPoint {
  const ForecastPoint(this.t, this.mean, this.low, this.high);

  final double t;
  final double mean;

  /// The likely range around the mean.
  final double low;
  final double high;
}

class Crossing {
  const Crossing({required this.level, required this.side, required this.limit, required this.inMin, this.at});

  factory Crossing.fromJson(Map<String, dynamic> j) => Crossing(
        level: _str(j['level']) ?? 'warning',
        side: _str(j['side']) ?? 'below',
        limit: _num(j['limit']) ?? 0,
        inMin: _num(j['in_min']) ?? 0,
        at: _time(j['at']),
      );

  /// The limit reached: warning or critical.
  final String level;

  /// below or above the limit.
  final String side;
  final double limit;

  /// Minutes from now: the time left.
  final double inMin;
  final DateTime? at;
}

class Forecast {
  const Forecast({
    required this.quantity,
    required this.unit,
    required this.generatedAt,
    required this.model,
    required this.horizonH,
    required this.history,
    required this.points,
    this.thresholds,
    this.nowValue,
    this.nowLevel,
    this.crossing,
    this.note,
  });

  factory Forecast.fromJson(Map<String, dynamic> j) {
    final now = _map(j['now']);
    return Forecast(
      quantity: _str(j['quantity']) ?? '',
      unit: _str(j['unit']) ?? '',
      generatedAt: _num(j['generated_at']) ?? 0,
      model: _str(j['model']) ?? '',
      horizonH: _int(j['horizon_h']) ?? 6,
      history: TimePoint.listFrom(j['history']),
      points: [
        if (j['forecast'] is List)
          for (final p in j['forecast'] as List)
            if (p is List && p.length >= 4 && p.every((x) => x is num))
              ForecastPoint((p[0] as num).toDouble(), (p[1] as num).toDouble(), (p[2] as num).toDouble(),
                  (p[3] as num).toDouble()),
      ],
      thresholds: Thresholds.from(j['thresholds']),
      nowValue: _num(now['value']),
      nowLevel: _str(now['level']),
      crossing: j['crossing'] is Map<String, dynamic> ? Crossing.fromJson(j['crossing']) : null,
      note: _str(j['note']),
    );
  }

  final String quantity;
  final String unit;

  /// When the server computed it, in Unix seconds: "now" on the chart.
  final double generatedAt;
  final String model;
  final int horizonH;

  /// The measured values of the last hours.
  final List<TimePoint> history;
  final List<ForecastPoint> points;
  final Thresholds? thresholds;
  final double? nowValue;
  final String? nowLevel;

  /// The first limit the forecast reaches (null: none within the horizon).
  final Crossing? crossing;

  /// Why there is no forecast, or which model was used instead.
  final String? note;
}

// Feeding (GET /api/feeding and /api/meals)

class Gate {
  const Gate({required this.decision, required this.reasons, required this.capG, required this.maxCapG, required this.pulseG});

  factory Gate.fromJson(Map<String, dynamic> j) => Gate(
        decision: _str(j['decision']) ?? 'suspend',
        reasons: _strings(j['reasons']),
        capG: _num(j['cap_g']) ?? 0,
        maxCapG: _num(j['max_cap_g']) ?? 0,
        pulseG: _num(j['pulse_g']) ?? 1,
      );

  /// allow, reduce or suspend.
  final String decision;
  final List<String> reasons;

  /// The usual cap now (after a reduction), and the highest one allowed.
  final double capG;
  final double maxCapG;
  final double pulseG;
}

class Slot {
  const Slot({required this.slot, required this.state, required this.reasons, this.at, this.decision, this.capG, this.mealId});

  factory Slot.fromJson(Map<String, dynamic> j) => Slot(
        slot: _str(j['slot']) ?? '',
        state: _str(j['state']) ?? '',
        reasons: _strings(j['reasons']),
        at: _time(j['at']),
        decision: _str(j['decision']),
        capG: _num(j['cap_g']),
        mealId: _int(j['meal_id']),
      );

  /// The planned time, like "11:00".
  final String slot;

  /// fed, due, next, planned, skipped, suspended or missed.
  final String state;
  final List<String> reasons;
  final DateTime? at;

  /// What the gate decided when the time came (null before).
  final String? decision;
  final double? capG;
  final int? mealId;

  String get stateLabel => const {
        'fed': 'Fed',
        'due': 'Due now',
        'next': 'Next',
        'planned': 'Planned',
        'skipped': 'Skipped',
        'suspended': 'Suspended by the gate',
        'missed': 'Missed',
      }[state] ??
      state;
}

class VisionScore {
  const VisionScore({required this.pulse, required this.stop, this.activity, this.baseline, this.pellets});

  factory VisionScore.fromJson(Map<String, dynamic> j) => VisionScore(
        pulse: _int(j['pulse']) ?? 0,
        stop: j['stop'] == 1 || j['stop'] == true,
        activity: _num(j['activity']),
        baseline: _num(j['baseline']),
        pellets: _int(j['pellets']),
      );

  final int pulse;

  /// The camera says the fish stopped eating.
  final bool stop;

  /// Fish activity index, and its value before the meal.
  final double? activity;
  final double? baseline;

  /// Pellets left on screen.
  final int? pellets;
}

class Meal {
  const Meal({
    required this.id,
    required this.status,
    required this.capG,
    required this.pulseG,
    required this.camera,
    required this.pulses,
    required this.deliveredG,
    required this.vision,
    this.createdAt,
    this.startedAt,
    this.endedAt,
    this.user,
    this.gate,
    this.endReason,
    this.cameraState,
    this.stopPulse,
    this.stopG,
    this.appetiteG,
    this.commandResult,
  });

  factory Meal.fromJson(Map<String, dynamic> j) => Meal(
        id: _int(j['id']) ?? 0,
        status: _str(j['status']) ?? '',
        capG: _num(j['cap_g']) ?? 0,
        pulseG: _num(j['pulse_g']) ?? 0,
        camera: _str(j['camera']) ?? 'shadow',
        pulses: _int(j['pulses']) ?? 0,
        deliveredG: _num(j['delivered_g']) ?? 0,
        vision: [for (final v in _maps(j['vision'])) VisionScore.fromJson(v)],
        createdAt: _time(j['created_at']),
        startedAt: _time(j['started_at']),
        endedAt: _time(j['ended_at']),
        user: _str(j['user']),
        gate: _str(j['gate']),
        endReason: _str(j['end_reason']),
        cameraState: _str(j['camera_state']),
        stopPulse: _int(j['stop_pulse']),
        stopG: _num(j['stop_g']),
        appetiteG: _num(j['appetite_g']),
        commandResult: _str(j['command_result']),
      );

  final int id;

  /// confirming, sending, feeding, done, unfinished, no_answer, refused, failed, cancelled.
  final String status;
  final double capG;
  final double pulseG;

  /// shadow: the camera's stop is only recorded; active: it stops the feeder.
  final String camera;
  final int pulses;
  final double deliveredG;

  /// The camera's score of each pulse (only in GET /api/feeding's "meal").
  final List<VisionScore> vision;
  final DateTime? createdAt;
  final DateTime? startedAt;
  final DateTime? endedAt;
  final String? user;
  final String? gate;
  final String? endReason;

  /// ok, or down when the camera unit did not answer.
  final String? cameraState;

  /// First pulse where the camera said "stop", and the grams delivered by then.
  final int? stopPulse;
  final double? stopG;

  /// Grams the fish wanted at this meal, when the camera could tell.
  final double? appetiteG;
  final String? commandResult;

  /// A new meal cannot start while this one is in one of these states.
  bool get inProgress => status == 'confirming' || status == 'sending' || status == 'feeding';

  /// Worth sending a stop (the node may be feeding).
  bool get canStop => const {'sending', 'feeding', 'no_answer', 'unfinished'}.contains(status);

  String get statusLabel => const {
        'confirming': 'Waiting for confirmation',
        'sending': 'Sending to the node',
        'feeding': 'Feeding',
        'done': 'Done',
        'unfinished': 'No end report from the node',
        'no_answer': 'No answer from the node',
        'refused': 'Refused by the node',
        'failed': 'Not sent',
        'cancelled': 'Cancelled',
      }[status] ??
      status;

  String get endLabel => const {
        'fish_stopped': 'the camera stopped it: the fish stopped eating',
        'cap_reached': 'the cap was reached',
        'stopped': 'stopped by staff',
      }[endReason] ??
      (endReason ?? '');
}

class Appetite {
  const Appetite({required this.meals, this.lastG, this.byCamera, this.averageG, this.changePct});

  factory Appetite.fromJson(Map<String, dynamic> j) => Appetite(
        meals: _int(j['meals']) ?? 0,
        lastG: _num(j['last_g']),
        byCamera: j['by_camera'] is bool ? j['by_camera'] as bool : null,
        averageG: _num(j['average_g']),
        changePct: _num(j['change_pct']),
      );

  /// How many earlier meals make the average.
  final int meals;
  final double? lastG;
  final bool? byCamera;
  final double? averageG;
  final double? changePct;
}

class FeedingStatus {
  const FeedingStatus({
    required this.cameraStop,
    required this.gate,
    required this.slots,
    required this.today,
    required this.appetite,
    this.meal,
  });

  factory FeedingStatus.fromJson(Map<String, dynamic> j) => FeedingStatus(
        cameraStop: _str(j['camera_stop']) ?? 'shadow',
        gate: Gate.fromJson(_map(j['gate'])),
        slots: [for (final s in _maps(j['slots'])) Slot.fromJson(s)],
        today: [for (final m in _maps(j['today'])) Meal.fromJson(m)],
        appetite: Appetite.fromJson(_map(j['appetite'])),
        meal: j['meal'] is Map<String, dynamic> ? Meal.fromJson(j['meal']) : null,
      );

  final String cameraStop;
  final Gate gate;
  final List<Slot> slots;

  /// Today's meals, newest first.
  final List<Meal> today;
  final Appetite appetite;

  /// The latest meal (in progress or finished), with the camera's scores.
  final Meal? meal;
}
