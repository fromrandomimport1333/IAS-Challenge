import 'dart:async';

import 'package:flutter/widgets.dart';

/// Asks the server again every few seconds, for a screen that shows live data.
///
/// A mixin adds these fields and methods to a State class:
/// `class _LiveTabState extends State<LiveTab> with Polling<LiveTab> { ... }`
/// The State only says how often ([pollEvery]) and what to fetch ([refresh]).
///
/// The tabs call [startPolling] when they come on screen and [stopPolling]
/// when they leave it: the hidden tabs of the IndexedStack stay built, and
/// they should not keep asking the server for data nobody looks at.
mixin Polling<T extends StatefulWidget> on State<T> {
  Timer? _timer;
  bool _busy = false;

  /// How often to refresh.
  Duration get pollEvery;

  /// Fetches fresh data and calls setState. Runs at once, then every [pollEvery].
  Future<void> refresh();

  bool get isPolling => _timer != null;

  void startPolling() {
    if (_timer != null) return;
    _tick();
    _timer = Timer.periodic(pollEvery, (_) => _tick());
  }

  void stopPolling() {
    _timer?.cancel();
    _timer = null;
  }

  Future<void> _tick() async {
    // A slow answer must not pile up requests: skip this turn if the last one is still running.
    if (_busy) return;
    _busy = true;
    try {
      await refresh();
    } finally {
      _busy = false;
    }
  }

  @override
  void dispose() {
    stopPolling(); // a timer left running would call setState on a screen that is gone
    super.dispose();
  }
}
