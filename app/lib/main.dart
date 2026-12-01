import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;

import 'screens/login_screen.dart';

// Every Flutter app starts here: runApp() puts the first widget on the screen.
void main() {
  runApp(const AquaApp());
}

/// The root of the app: its name, its colours and its first screen.
class AquaApp extends StatelessWidget {
  const AquaApp({super.key, this.httpClient});

  /// Only the tests set it: a fake server that answers in place of the laptop.
  final http.Client? httpClient;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Nursery Tank',
      debugShowCheckedModeBanner: false, // hides the "DEBUG" ribbon
      theme: ThemeData(
        // One seed colour: Flutter derives every other colour of the app from it.
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF7A5AA6)),
      ),
      home: LoginScreen(httpClient: httpClient),
    );
  }
}
