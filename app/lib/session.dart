import 'api/api_client.dart';
import 'api/models.dart';

/// Who is logged in, and the client that talks to the server for them.
/// Each screen receives it in its constructor, so the data flow stays visible.
class Session {
  const Session({required this.api, required this.user});

  final ApiClient api;
  final User user;
}
