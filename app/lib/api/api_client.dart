import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;

import 'models.dart';

/// An error answer from the server, or no answer at all.
class ApiException implements Exception {
  ApiException(this.statusCode, this.message);

  /// The HTTP status (401, 409...), or 0 when the server could not be reached.
  final int statusCode;

  /// A sentence to show to the user (the server's "detail" when it gave one).
  final String message;

  @override
  String toString() => message;
}

/// Talks to the laptop server. Every screen goes through this class, so the
/// address, the login token and the error handling are written only once.
class ApiClient {
  ApiClient(String baseUrl, {http.Client? httpClient})
      : baseUrl = baseUrl.trim().replaceAll(RegExp(r'/+$'), ''), // no "/" at the end
        _http = httpClient ?? http.Client();

  final String baseUrl;
  final http.Client _http;
  String? _token;

  /// Passed on to the next login screen, so the tests' fake server stays in use.
  http.Client get httpClient => _http;

  /// Called when the server answers 401 to a logged-in request: the login
  /// has expired. The home screen sets it, to go back to the login screen.
  void Function()? onUnauthorized;

  // A confirmed command can wait up to 10 s for the node, so give it more.
  static const _timeout = Duration(seconds: 20);

  // Session

  Future<User> login(String email, String password) async {
    final json = await _send('POST', '/api/login', body: {'email': email, 'password': password});
    _token = json['token'] as String;
    return User.fromJson(json['user'] as Map<String, dynamic>);
  }

  Future<void> logout() async {
    try {
      await _send('POST', '/api/logout');
    } on ApiException {
      // Already logged out on the server, or unreachable: nothing more to do.
    }
    _token = null;
  }

  // Data

  Future<TankSummary> tank() async => TankSummary.fromJson(await _send('GET', '/api/tank'));

  Future<Controls> controls() async => Controls.fromJson(await _send('GET', '/api/controls'));

  Future<Series> readings(String quantity, {int minutes = 360}) async => Series.fromJson(
      await _send('GET', '/api/readings?quantity=$quantity&minutes=$minutes&max_points=300'));

  Future<Forecast> forecast(String quantity) async =>
      Forecast.fromJson(await _send('GET', '/api/forecast?quantity=$quantity'));

  Future<FeedingStatus> feeding() async => FeedingStatus.fromJson(await _send('GET', '/api/feeding'));

  Future<List<Meal>> meals({int days = 7}) async {
    final list = await _send('GET', '/api/meals?days=$days') as List<dynamic>;
    return [for (final item in list) Meal.fromJson(item as Map<String, dynamic>)];
  }

  // Alerts

  Future<List<AlertItem>> alerts({int limit = 100}) async {
    final list = await _send('GET', '/api/alerts?limit=$limit') as List<dynamic>;
    return [for (final item in list) AlertItem.fromJson(item as Map<String, dynamic>)];
  }

  Future<AlertItem> acknowledge(int alertId) async =>
      AlertItem.fromJson(await _send('POST', '/api/alerts/$alertId/acknowledge'));

  Future<AlertItem> setCause(int alertId, String cause) async =>
      AlertItem.fromJson(await _send('POST', '/api/alerts/$alertId/cause', body: {'cause': cause}));

  // Commands: prepare, then confirm or cancel (two steps)

  /// An override: [action] is "on" (for [durationS] seconds) or "off".
  Future<Command> prepareOverride(String actuator, String action, {int? durationS, String? reason}) async =>
      Command.fromJson(await _send('POST', '/api/commands', body: {
        'actuator': actuator,
        'action': action,
        // "if" inside a map: the entry is left out when there is no value.
        if (durationS != null) 'duration_s': durationS,
        if (reason != null && reason.isNotEmpty) 'reason': reason,
      }));

  /// A meal with a cap; null lets the server use the gate's cap.
  Future<Command> prepareMeal({double? capG}) async =>
      Command.fromJson(await _send('POST', '/api/feeding/start', body: {if (capG != null) 'cap_g': capG}));

  Future<Command> confirm(String commandId) async =>
      Command.fromJson(await _send('POST', '/api/commands/$commandId/confirm'));

  Future<Command> cancel(String commandId) async =>
      Command.fromJson(await _send('POST', '/api/commands/$commandId/cancel'));

  /// Stopping a meal is sent at once (it is the safe direction).
  Future<Command> stopMeal() async => Command.fromJson(await _send('POST', '/api/feeding/stop'));

  /// Skips the next planned meal; returns its time, like "14:00".
  Future<String> skipNextMeal() async {
    final json = await _send('POST', '/api/feeding/skip') as Map<String, dynamic>;
    return json['slot'] as String;
  }

  // The one place that sends requests

  Future<dynamic> _send(String method, String path, {Object? body}) async {
    final headers = <String, String>{
      'Accept': 'application/json',
      if (body != null) 'Content-Type': 'application/json',
      if (_token != null) 'Authorization': 'Bearer $_token',
    };
    http.Response response;
    try {
      final uri = Uri.parse('$baseUrl$path');
      final request = method == 'GET'
          ? _http.get(uri, headers: headers)
          : _http.post(uri, headers: headers, body: body == null ? null : jsonEncode(body));
      response = await request.timeout(_timeout);
    } on TimeoutException {
      throw ApiException(0, 'The server did not answer in time.');
    } on Exception {
      // No network, server stopped, address mistyped...
      throw ApiException(0, 'Cannot reach the server at $baseUrl.');
    } on ArgumentError {
      throw ApiException(0, 'The server address $baseUrl is not valid.');
    }

    // The server writes UTF-8 ("°C"). response.body would read it as Latin-1,
    // because the server does not name the charset, so decode the bytes ourselves.
    final text = utf8.decode(response.bodyBytes, allowMalformed: true);
    dynamic json;
    try {
      json = text.isEmpty ? null : jsonDecode(text);
    } on FormatException {
      throw ApiException(response.statusCode, 'The answer is not JSON. Is this the tank server\'s address?');
    }
    if (response.statusCode >= 200 && response.statusCode < 300) return json;
    if (response.statusCode == 401 && _token != null) onUnauthorized?.call();
    throw ApiException(response.statusCode, _detail(json) ?? 'Server error ${response.statusCode}.');
  }

  /// FastAPI puts the reason in "detail": a sentence, or a list of field errors.
  static String? _detail(dynamic json) {
    if (json is! Map<String, dynamic>) return null;
    final detail = json['detail'];
    if (detail is String) return detail;
    if (detail is List && detail.isNotEmpty && detail.first is Map) {
      final message = (detail.first as Map)['msg'];
      if (message is String) return message;
    }
    return null;
  }
}
