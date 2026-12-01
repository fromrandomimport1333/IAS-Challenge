// Widget tests run the app without a phone: "flutter test" in the project folder.
// The tester taps and types like a user, then we check what is on the screen.
//
// A fake server (MockClient) answers the app's requests with fixed JSON, the
// same shapes as the real server (see API.md), so the tests need no laptop.

import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:aqua_app/main.dart';

const now = 1795634962.0; // a fixed server time, in Unix seconds

const criticalAlert = {
  'id': 1,
  'kind': 'threshold',
  'quantity': 'do_pct',
  'level': 'critical',
  'message': 'do_pct is 55 %, below the critical limit of 60 %.',
  'value': 55.0,
  'active': true,
  'opened_at': now - 120,
};

/// What the fake server answers, by path.
Object? answer(http.Request request) {
  switch (request.url.path) {
    case '/api/login':
      return {
        'token': 'test-token',
        'expires_at': now + 43200,
        'user': {'id': 1, 'email': 'op@example.com', 'name': 'Operator One', 'role': 'operator'},
      };
    case '/api/tank':
      return {
        'tank': {'id': 'n1', 'name': 'Nursery tank N1'},
        'node': {'online': true, 'status': 'online', 'last_seen': now, 'info': {'fw': 'fake-node 2.0'}},
        'mode': 'auto',
        'readings': {
          'do_pct': {
            'value': 55.0,
            'unit': '%',
            'ts': now,
            'level': 'critical',
            'thresholds': {'low_warning': 80.0, 'high_warning': null, 'low_critical': 60.0, 'high_critical': null},
            'change_10min': -12.5,
          },
          'temp_c': {'value': 21.4, 'unit': '°C', 'ts': now, 'level': 'ok', 'thresholds': null, 'change_10min': 0.0},
        },
        'actuators': {'o2_valve': true, 'air_boost': true, 'heater': false, 'feeder': false},
        'labels': {'o2_valve': 'O2 valve', 'air_boost': 'Air boost', 'heater': 'Heater', 'feeder': 'Feeder'},
        'active_alerts': 2,
        'active_critical': 1,
        'critical_alerts': [criticalAlert],
        'server_time': now,
      };
    case '/api/controls':
      return {
        'actuators': [
          {'name': 'o2_valve', 'label': 'O2 valve', 'on': true, 'override_until': null, 'last_command': null},
          {'name': 'heater', 'label': 'Heater', 'on': false, 'override_until': null, 'last_command': null},
        ],
        'max_duration_s': 3600,
        'confirm_window_s': 60,
        'mode': 'auto',
        'server_time': now,
      };
    case '/api/alerts':
      return [
        criticalAlert,
        {'id': 2, 'kind': 'forecast', 'level': 'warning', 'message': 'do_pct forecast: soon critical.', 'active': true},
      ];
    case '/api/feeding':
      return {
        'camera_stop': 'shadow',
        'plan': ['08:00', '11:00'],
        'gate': {'decision': 'suspend', 'reasons': ['do_pct is 55 %, below 70 %.'], 'cap_g': 0, 'max_cap_g': 0, 'pulse_g': 2},
        'slots': [
          {'slot': '08:00', 'at': now - 3600, 'state': 'fed', 'reasons': [], 'meal_id': 1},
          {'slot': '11:00', 'at': now + 3600, 'state': 'next', 'reasons': []},
        ],
        'meal': null,
        'today': [],
        'appetite': {'last_g': null, 'meals': 0},
        'server_time': now,
      };
    case '/api/meals':
      return [];
    case '/api/forecast':
      return {
        'quantity': 'do_pct',
        'unit': '%',
        'generated_at': now,
        'model': 'trend',
        'horizon_h': 6,
        'step_min': 10,
        'thresholds': {'low_warning': 80.0, 'low_critical': 60.0},
        'now': {'value': 72.0, 'ts': now, 'level': 'warning'},
        'history': [
          [now - 600, 82.0],
          [now, 72.0],
        ],
        'forecast': [
          [now + 600, 62.0, 60.0, 64.0],
          [now + 1200, 52.0, 49.0, 55.0],
        ],
        'crossing': {'level': 'critical', 'side': 'below', 'limit': 60.0, 'at': now + 720, 'in_min': 12.0},
        'note': null,
      };
  }
  return null;
}

/// The fake server: JSON in UTF-8, like the real one ("°C").
MockClient fakeServer() => MockClient((request) async {
      final body = answer(request);
      if (body == null) return http.Response('{"detail": "Not found"}', 404);
      return http.Response.bytes(utf8.encode(jsonEncode(body)), 200,
          headers: {'content-type': 'application/json'});
    });

// The title in the top bar of the screen that is showing.
Finder appBarTitle(String text) => find.descendant(of: find.byType(AppBar), matching: find.text(text));

/// Lets the requests answer and the screen transitions finish.
Future<void> settle(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 500));
  await tester.pump(const Duration(milliseconds: 500));
}

void main() {
  setUp(() {
    // The phone storage, replaced by an empty one in memory.
    SharedPreferences.setMockInitialValues({});
  });

  testWidgets('the login form refuses empty fields', (tester) async {
    await tester.pumpWidget(AquaApp(httpClient: fakeServer()));
    expect(find.text('Nursery Tank'), findsOneWidget);

    await tester.tap(find.text('Log in'));
    await tester.pump(); // draw again, so the error messages appear

    expect(find.text('Enter your email'), findsOneWidget);
    expect(find.text('Enter your password'), findsOneWidget);
  });

  testWidgets('log in, see the water, the banner, the alerts and the tabs', (tester) async {
    await tester.pumpWidget(AquaApp(httpClient: fakeServer()));
    await tester.pump();

    await tester.enterText(find.widgetWithText(TextFormField, 'Email'), 'op@example.com');
    await tester.enterText(find.widgetWithText(TextFormField, 'Password'), 'password-op');
    await tester.tap(find.text('Log in'));
    await settle(tester);

    // Live tab: the readings, the critical banner and the bell's number.
    expect(appBarTitle('Live'), findsOneWidget);
    expect(find.text('Dissolved oxygen'), findsOneWidget);
    expect(find.text('55.0 %'), findsOneWidget);
    expect(find.text('21.4 °C'), findsOneWidget);
    expect(find.text('CRITICAL: do_pct is 55 %, below the critical limit of 60 %.'), findsOneWidget);
    expect(find.descendant(of: find.byType(Badge), matching: find.text('2')), findsOneWidget);

    // The bell opens the alerts; Back returns to the tab.
    await tester.tap(find.byIcon(Icons.notifications));
    await settle(tester);
    expect(appBarTitle('Alerts'), findsOneWidget);
    expect(find.text('Active (2)'), findsOneWidget);
    expect(find.text('do_pct forecast: soon critical.'), findsOneWidget);
    await tester.pageBack();
    await settle(tester);
    expect(appBarTitle('Live'), findsOneWidget);

    // Feeding tab: the gate suspends feeding, so Start is greyed out.
    await tester.tap(find.byIcon(Icons.restaurant));
    await settle(tester);
    expect(appBarTitle('Feeding'), findsOneWidget);
    expect(find.text('Suspend'), findsOneWidget);
    final start = tester.widget<ButtonStyleButton>(
      find.ancestor(of: find.text('Start a meal'), matching: find.bySubtype<ButtonStyleButton>()),
    );
    expect(start.onPressed, isNull);

    // Forecast tab: the time left before the critical limit.
    await tester.tap(find.byIcon(Icons.timeline));
    await settle(tester);
    expect(appBarTitle('Forecast'), findsOneWidget);
    expect(find.text('Critical limit in about 12 min'), findsOneWidget);

    // Remove the app, so its timers stop before the test ends.
    await tester.pumpWidget(const SizedBox());
  });
}
