import 'package:flutter/material.dart';

import '../api/api_client.dart';
import '../api/models.dart';

/// Runs a command in two steps, as in sequence diagram 3:
///   1. prepare: the server checks the command and keeps it, waiting;
///   2. the operator reads the server's own summary and confirms, or cancels;
///   3. the server sends it to the node and answers with the node's result.
/// Showing the server's summary (not the app's) means the operator confirms
/// exactly what the server is about to send.
///
/// Returns the final command, or null if it was cancelled or failed.
Future<Command?> runTwoStepCommand(
  BuildContext context,
  ApiClient api,
  Future<Command> Function() prepare,
) async {
  // Taken before any await: the screen may change while we wait.
  final messenger = ScaffoldMessenger.of(context);
  Command prepared;
  try {
    prepared = await prepare();
  } on ApiException catch (e) {
    messenger.showSnackBar(SnackBar(content: Text(e.message)));
    return null;
  }
  if (!context.mounted) return null;

  final confirmed = await showDialog<bool>(
    context: context,
    barrierDismissible: false, // a tap outside must not count as an answer
    builder: (context) => AlertDialog(
      title: const Text('Confirm the command'),
      content: Text('${prepared.summary}\n\n'
          'The server keeps it for ${prepared.secondsToConfirm} s. After that it expires.'),
      actions: [
        TextButton(onPressed: () => Navigator.of(context).pop(false), child: const Text('Cancel')),
        FilledButton(onPressed: () => Navigator.of(context).pop(true), child: const Text('Confirm')),
      ],
    ),
  );

  if (confirmed != true) {
    try {
      await api.cancel(prepared.id);
    } on ApiException {
      // Already expired on the server: nothing to cancel.
    }
    messenger.showSnackBar(const SnackBar(content: Text('Command cancelled.')));
    return null;
  }

  // The confirm call waits for the node's answer (up to about 10 s).
  messenger.showSnackBar(SnackBar(
    content: Text('Sending: ${prepared.summary}'),
    duration: const Duration(seconds: 15),
  ));
  try {
    final done = await api.confirm(prepared.id);
    messenger.hideCurrentSnackBar();
    messenger.showSnackBar(SnackBar(content: Text(done.outcome)));
    return done;
  } on ApiException catch (e) {
    messenger.hideCurrentSnackBar();
    messenger.showSnackBar(SnackBar(content: Text(e.message)));
    return null;
  }
}

/// A simple yes or no question before an action. Returns true for yes.
Future<bool> askYesNo(BuildContext context, String title, String text, String yes) async {
  final answer = await showDialog<bool>(
    context: context,
    builder: (context) => AlertDialog(
      title: Text(title),
      content: Text(text),
      actions: [
        TextButton(onPressed: () => Navigator.of(context).pop(false), child: const Text('No')),
        FilledButton(onPressed: () => Navigator.of(context).pop(true), child: Text(yes)),
      ],
    ),
  );
  return answer == true;
}
