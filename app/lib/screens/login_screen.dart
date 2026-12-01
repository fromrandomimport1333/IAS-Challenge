import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import '../api/api_client.dart';
import '../config.dart';
import '../session.dart';
import 'home_screen.dart';

/// The first screen: server address, email and password.
///
/// "Log in" sends them to POST /api/login. The server answers with a token
/// that the ApiClient keeps and sends with every later request. The server
/// address and the email are remembered on the phone for next time; the
/// password never is.
class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key, this.httpClient, this.message});

  /// Only the tests set it (a fake server).
  final http.Client? httpClient;

  /// Shown above the form, for example "Your session has expired".
  final String? message;

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  // The form key lets us ask every field of the form to check itself at once.
  final _formKey = GlobalKey<FormState>();

  // A controller holds what the user typed in a field, so we can read it later.
  final _server = TextEditingController(text: AppConfig.defaultServer);
  final _email = TextEditingController();
  final _password = TextEditingController();

  bool _hidePassword = true;
  bool _busy = false; // true while waiting for the server's answer
  String? _error;

  @override
  void initState() {
    super.initState();
    _loadSaved();
  }

  @override
  void dispose() {
    // Controllers use memory: free them when the screen goes away.
    _server.dispose();
    _email.dispose();
    _password.dispose();
    super.dispose();
  }

  /// Fills in the server address and email used last time.
  Future<void> _loadSaved() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      if (!mounted) return;
      setState(() {
        _server.text = prefs.getString('server') ?? _server.text;
        _email.text = prefs.getString('email') ?? _email.text;
      });
    } on Exception {
      // Storage not available (some test setups): the fields keep their defaults.
    }
  }

  Future<void> _save() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString('server', _server.text.trim());
      await prefs.setString('email', _email.text.trim());
    } on Exception {
      // Not remembered this time; logging in still works.
    }
  }

  Future<void> _logIn() async {
    // validate() runs every validator below; each wrong field shows its message.
    if (!_formKey.currentState!.validate()) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    final api = ApiClient(_server.text, httpClient: widget.httpClient);
    try {
      final user = await api.login(_email.text.trim(), _password.text);
      await _save();
      if (!mounted) return; // the screen may have closed while we waited
      // pushReplacement swaps this screen for the home screen, so the phone's
      // Back button cannot bring the user back to the login form.
      Navigator.of(context).pushReplacement(
        MaterialPageRoute(builder: (_) => HomeScreen(session: Session(api: api, user: user))),
      );
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = e.message;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      body: SafeArea(
        child: Center(
          // Scrolls if the keyboard covers part of the form on a small phone.
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: ConstrainedBox(
              // Keeps the form narrow on a wide screen, such as Chrome.
              constraints: const BoxConstraints(maxWidth: 420),
              child: Form(
                key: _formKey,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Icon(Icons.waves, size: 64, color: theme.colorScheme.primary),
                    const SizedBox(height: 12),
                    Text('Nursery Tank', textAlign: TextAlign.center, style: theme.textTheme.headlineMedium),
                    const SizedBox(height: 24),
                    if (widget.message != null)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 16),
                        child: Text(widget.message!, textAlign: TextAlign.center),
                      ),
                    TextFormField(
                      controller: _server,
                      keyboardType: TextInputType.url,
                      decoration: const InputDecoration(
                        labelText: 'Server address',
                        hintText: 'http://192.168.1.50:8000',
                        helperText: 'Phone: the laptop\'s Wi-Fi address. Android emulator: http://10.0.2.2:8000',
                        border: OutlineInputBorder(),
                      ),
                      // A validator returns an error message, or null when the value is fine.
                      validator: (value) {
                        final text = value?.trim() ?? '';
                        if (!text.startsWith('http://') && !text.startsWith('https://')) {
                          return 'Start with http:// or https://';
                        }
                        return null;
                      },
                    ),
                    const SizedBox(height: 16),
                    TextFormField(
                      controller: _email,
                      keyboardType: TextInputType.emailAddress,
                      decoration: const InputDecoration(labelText: 'Email', border: OutlineInputBorder()),
                      validator: (value) => (value ?? '').contains('@') ? null : 'Enter your email',
                    ),
                    const SizedBox(height: 16),
                    TextFormField(
                      controller: _password,
                      obscureText: _hidePassword,
                      decoration: InputDecoration(
                        labelText: 'Password',
                        border: const OutlineInputBorder(),
                        suffixIcon: IconButton(
                          icon: Icon(_hidePassword ? Icons.visibility : Icons.visibility_off),
                          // setState tells Flutter "something changed, draw me again".
                          onPressed: () => setState(() => _hidePassword = !_hidePassword),
                        ),
                      ),
                      validator: (value) => (value ?? '').isEmpty ? 'Enter your password' : null,
                      onFieldSubmitted: (_) => _logIn(), // the Enter key logs in
                    ),
                    if (_error != null)
                      Padding(
                        padding: const EdgeInsets.only(top: 12),
                        child: Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
                      ),
                    const SizedBox(height: 24),
                    FilledButton(
                      onPressed: _busy ? null : _logIn, // null greys the button out
                      child: _busy
                          ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                          : const Text('Log in'),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
