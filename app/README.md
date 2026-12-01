# Nursery Tank app (Flutter)

The staff app for tank N1. It talks only to the laptop server (`aqua-server`, version 2), over HTTP.

| Screen | What it shows and does |
|---|---|
| Login | server address, email, password; remembers the address and email (never the password) |
| Live tab | DO, temperature and pH with their level colour, limits and 10-minute trend (tap one for its curve over 1 h, 6 h or 24 h); the node chip (online, waiting, no data, offline, or no link to the broker; see the server README); the mode; every actuator on or off; manual overrides of the O2 valve, air boost and heater for a set time, confirmed in two steps |
| Feeding tab | the feeding gate (allow, reduce or suspend, and why); the meal in progress or the last one: grams against the cap, fish activity and pellets left per pulse, where the camera says stop; Start a meal with a cap, Stop, Skip next; today's plan; appetite per meal over 7 days |
| Forecast tab | DO or temperature: the last 6 h measured and the next 6 h forecast with its likely range and the limits; the headline "Critical limit in about 12 min" |
| Alerts (bell) | active alerts (critical first) and past ones; Acknowledge; Record cause (operators) |
| On every tab | the bell with the number of active alerts, and a red banner while a critical alert is active |

Viewers see everything; only operators get the command buttons (the server checks it too).

## 1. What you need

- Flutter 3.29 or newer (run `flutter --version`). The chart package needs at least 3.27.4.
- The server, version 2, running (see its README), with the simulated node if the tank is not wired yet.

The app imports `package:flutter/material.dart`, which works on every Flutter version. From Flutter 3.47 on, that import is marked deprecated in favour of the `material_ui` package: you then see a blue "deprecated" hint on the first line of each file. It is only a hint; the app builds and runs.

## 2. Set up the project

This folder holds only the app's own code (`lib` and `test`). Flutter generates the rest (Android, iOS, web folders and `pubspec.yaml`), so the repository does not store it.

a. In this `app` folder, run `flutter create --project-name aqua_app .` (the dot means "here"). It adds the platform folders around the existing code.

b. If Flutter replaced `lib/main.dart` or `test/widget_test.dart` with its counter demo, restore ours with `git checkout -- lib test`.

c. Add the packages the app uses, in the project folder (where `pubspec.yaml` is):

```
flutter pub add http shared_preferences fl_chart
```

This writes them into `pubspec.yaml` and downloads them. Without this step, the build fails with hundreds of errors such as "The method 'Text' isn't defined": Dart cannot find the packages, so nothing that comes from them exists.

d. Android only: the app talks to the laptop over plain `http://`, which Android blocks by default. Open `android/app/src/main/AndroidManifest.xml` and add two lines, so that its top reads:

```xml
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <uses-permission android:name="android.permission.INTERNET"/>
    <application
        android:label="aqua_app"
        android:name="${applicationName}"
        android:usesCleartextTraffic="true"
        android:icon="@mipmap/ic_launcher">
```

The two new lines are `<uses-permission .../>` (the app may use the network) and `android:usesCleartextTraffic="true"` (plain `http://` is allowed).

Over Tailscale Funnel (`https://...ts.net`) the second change is not needed. On an iPhone, plain `http://` also needs an exception (`NSAppTransportSecurity` in `ios/Runner/Info.plist`); `https://` through Funnel works as is.

## 3. Run it

1. Start the server and the simulated node on the laptop (server README, sections 5 and 6). For a lively demo: `python tools/fake_node.py --host localhost --speed 10 --do-drop-from 300 --do-drop-until 900`.
2. `flutter run` and choose the phone, the emulator or Chrome.
3. Log in. Server address: on a phone on the same Wi-Fi, `http://<laptop-ip>:8000`; on the Android emulator, `http://10.0.2.2:8000`; in Chrome on the laptop, `http://localhost:8000`.

To test without the server: `flutter test` runs the two tests in `test/widget_test.dart` with a fake server.

## 4. How the code is organised

| File | Role |
|---|---|
| `lib/main.dart` | starts the app: theme (one seed colour) and the login screen |
| `lib/config.dart` | names of the readings, refresh times, override durations |
| `lib/session.dart` | who is logged in, and the client that talks for them |
| `lib/api/api_client.dart` | every call to the server, the token, the error messages |
| `lib/api/models.dart` | the server's JSON turned into Dart classes |
| `lib/screens/login_screen.dart` | login |
| `lib/screens/home_screen.dart` | the three tabs, the bell, the red banner, going back to login when the session expires |
| `lib/screens/live_tab.dart` | Live tab and the override dialogs |
| `lib/screens/reading_screen.dart` | the curve of one reading |
| `lib/screens/feeding_tab.dart` | Feeding tab and the cap dialog |
| `lib/screens/forecast_tab.dart` | Forecast tab |
| `lib/screens/alerts_screen.dart` | alerts, acknowledgment, causes |
| `lib/widgets/polling.dart` | asks the server again every few seconds while a screen is shown |
| `lib/widgets/command_flow.dart` | the two-step command: prepare, read the server's summary, confirm |
| `lib/widgets/line_chart_box.dart` | the charts (fl_chart): axes, limits, the forecast's range |
| `lib/widgets/value_card.dart` | one reading of the Live tab |
| `lib/widgets/common.dart` | colours of the levels, cards, chips, legends |
| `lib/util/format.dart` | times, durations, numbers with units |

How the data moves: the home screen asks for `GET /api/tank` every 5 s whatever the tab (the bell and the banner need it) and passes the result to the Live tab. Each tab asks for its own data only while it is on screen. A command is prepared on the server, shown with the server's own summary, then confirmed; the answer says what the node did. A `401` anywhere sends the app back to the login screen.

## 5. What was checked

- The code was checked with the Dart analyzer 3.14, with Flutter's lint rules, against two Flutter versions: 3.29.0 (no issues) and the stable branch of 19 November 2026 (no errors or warnings; only the deprecation hint above). Packages: `fl_chart` 1.3.1, `shared_preferences` 2.5.6 and the current source of `http` (1.7 in development).
- The API client and the JSON classes were run against real answers of the server version 2, including the five node states and an answer from an older server without them.
- The app itself was not run on a phone, an emulator or Chrome, and `flutter test` was not run: tell me what you see or any error, with its message.

## Not included

Push notifications on the phone (Firebase Cloud Messaging, for the MVP: Telegram covers alerts for now), switching the tank to maintenance mode, the batch register, meal validation by the biologist.
