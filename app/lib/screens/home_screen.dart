import 'package:flutter/material.dart';

import '../api/api_client.dart';
import '../api/models.dart';
import '../config.dart';
import '../session.dart';
import '../widgets/common.dart';
import '../widgets/polling.dart';
import 'alerts_screen.dart';
import 'feeding_tab.dart';
import 'forecast_tab.dart';
import 'live_tab.dart';
import 'login_screen.dart';

/// The screen after login: three tabs chosen with the bar at the bottom, and
/// on every tab the bell (number of active alerts) and, while a critical
/// alert is active, a red banner.
///
/// This screen asks the server for the tank summary every 5 s, whatever the
/// tab: the bell and the banner need it, and the Live tab shows it too.
class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key, required this.session});

  final Session session;

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> with Polling<HomeScreen> {
  int _tab = 0; // 0 = Live, 1 = Feeding, 2 = Forecast
  TankSummary? _tank;
  String? _error;
  bool _leaving = false;

  static const _titles = ['Live', 'Feeding', 'Forecast'];

  @override
  Duration get pollEvery => AppConfig.refreshEvery;

  @override
  void initState() {
    super.initState();
    // Any 401 from the server, on any screen, brings the user back here first.
    widget.session.api.onUnauthorized = () => _backToLogin('Your session has expired. Log in again.');
    startPolling();
  }

  @override
  Future<void> refresh() async {
    try {
      final tank = await widget.session.api.tank();
      if (!mounted) return;
      setState(() {
        _tank = tank;
        _error = null;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _error = e.message); // the last data stays on screen
    }
  }

  Future<void> _openAlerts() async {
    // push (not pushReplacement): the alerts screen goes on top of the tabs,
    // so the Back button returns to them.
    await Navigator.of(context).push(
      MaterialPageRoute(builder: (_) => AlertsScreen(session: widget.session)),
    );
    await refresh(); // the count may have changed
  }

  Future<void> _logOut() async {
    await widget.session.api.logout();
    _backToLogin(null);
  }

  void _backToLogin(String? message) {
    if (_leaving || !mounted) return; // several requests may get a 401 at once
    _leaving = true;
    stopPolling();
    // Remove every screen (tabs, alerts...) and show the login screen alone.
    Navigator.of(context).pushAndRemoveUntil(
      MaterialPageRoute(
        builder: (_) => LoginScreen(httpClient: widget.session.api.httpClient, message: message),
      ),
      (route) => false,
    );
  }

  @override
  Widget build(BuildContext context) {
    final tank = _tank;
    final count = tank?.activeAlerts ?? 0;
    final critical = tank?.criticalAlerts ?? const <AlertItem>[];
    final user = widget.session.user;
    return Scaffold(
      appBar: AppBar(
        title: Text(_titles[_tab]),
        actions: [
          IconButton(
            tooltip: 'Alerts',
            // Badge puts a small number on the icon; hidden while it is 0.
            icon: Badge.count(
              count: count,
              isLabelVisible: count > 0,
              backgroundColor: critical.isNotEmpty ? Levels.critical : null,
              child: const Icon(Icons.notifications),
            ),
            onPressed: _openAlerts,
          ),
          PopupMenuButton<String>(
            icon: const Icon(Icons.account_circle),
            itemBuilder: (_) => [
              PopupMenuItem(enabled: false, child: Text('${user.name} (${user.role})')),
              const PopupMenuItem(value: 'logout', child: Text('Log out')),
            ],
            onSelected: (value) {
              if (value == 'logout') _logOut();
            },
          ),
        ],
      ),
      body: Column(
        children: [
          if (_error != null) _ConnectionStrip(text: _error!),
          if (critical.isNotEmpty) _CriticalBanner(alert: critical.first, others: critical.length - 1, onOpen: _openAlerts),
          Expanded(
            // IndexedStack builds the three tabs once and shows only the chosen one.
            // A tab therefore keeps its state (scroll position, chosen reading...)
            // when you switch to another tab and back.
            child: IndexedStack(
              index: _tab,
              children: [
                LiveTab(session: widget.session, tank: tank, active: _tab == 0, onRefreshTank: refresh),
                FeedingTab(session: widget.session, active: _tab == 1),
                ForecastTab(session: widget.session, active: _tab == 2),
              ],
            ),
          ),
        ],
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: (index) => setState(() => _tab = index),
        destinations: const [
          NavigationDestination(icon: Icon(Icons.dashboard), label: 'Live'),
          NavigationDestination(icon: Icon(Icons.restaurant), label: 'Feeding'),
          NavigationDestination(icon: Icon(Icons.timeline), label: 'Forecast'),
        ],
      ),
    );
  }
}

/// The red banner of a critical alert, on every tab. A tap opens the alerts.
class _CriticalBanner extends StatelessWidget {
  const _CriticalBanner({required this.alert, required this.others, required this.onOpen});

  final AlertItem alert;
  final int others; // other critical alerts besides this one
  final VoidCallback onOpen;

  @override
  Widget build(BuildContext context) {
    const white = TextStyle(color: Colors.white, fontWeight: FontWeight.w600);
    return Material(
      color: Levels.critical,
      child: InkWell(
        onTap: onOpen,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
          child: Row(
            children: [
              const Icon(Icons.warning, color: Colors.white),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('CRITICAL: ${alert.message}', style: white),
                    Text(
                      [
                        alert.acknowledgedAt == null ? 'Not acknowledged' : 'Acknowledged',
                        if (others > 0) '$others more critical',
                      ].join(' · '),
                      style: const TextStyle(color: Colors.white70, fontSize: 12),
                    ),
                  ],
                ),
              ),
              const Icon(Icons.chevron_right, color: Colors.white),
            ],
          ),
        ),
      ),
    );
  }
}

/// A thin strip when the server cannot be reached; the data below is the last received.
class _ConnectionStrip extends StatelessWidget {
  const _ConnectionStrip({required this.text});

  final String text;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      width: double.infinity,
      color: scheme.errorContainer,
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
      child: Text('$text Retrying every ${AppConfig.refreshEvery.inSeconds} s.',
          style: TextStyle(color: scheme.onErrorContainer, fontSize: 12)),
    );
  }
}
