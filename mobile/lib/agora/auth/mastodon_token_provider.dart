import 'dart:convert';

import 'package:http/http.dart' as http;

import 'oidc_browser.dart';
import 'token_provider.dart';
import 'token_store.dart';

/// Mastodon's own OAuth token for the Home feed (Mastodon rejects Keycloak tokens).
///
/// 1. Register the app once per server: `POST /api/v1/apps` (client_name,
///    redirect_uris, scopes, website) -> client_id / client_secret, saved in [store].
/// 2. Authorization code in the system browser at `/oauth/authorize`; Mastodon's
///    login page offers "Log in with Agora" (Mastodon OIDC against Keycloak), so
///    with the Keycloak browser session from the Agora sign-in this is one tap.
/// 3. Code exchange at `/oauth/token` (done by AppAuth); Mastodon tokens do not expire.
///
/// Written from docs.joinmastodon.org (methods/apps, methods/oauth). Never run
/// against a live Mastodon (2026-12-05).
class MastodonTokenProvider extends TokenProvider {
  MastodonTokenProvider({required this.baseUrl, required this.store, required this.browser,
    this.redirectUri = 'org.agora.app:/mastodon', http.Client? httpClient})
    : _http = httpClient ?? http.Client();

  final Uri baseUrl;
  final TokenStore store;
  final OidcBrowser browser;
  final String redirectUri;
  final http.Client _http;
  String? _token;

  static const scopes = ['read', 'write', 'follow', 'push'];
  static const tokenKey = 'agora.mastodon.token';
  static const appKey = 'agora.mastodon.app';

  String get _base => baseUrl.toString().replaceAll(RegExp(r'/+$'), '');

  @override
  bool get interactive => true;

  @override
  Future<String?> accessToken() async => _token;

  @override
  Future<bool> restore() async {
    _token = await store.read(tokenKey);
    return _token != null;
  }

  /// Returns (client_id, client_secret), registering the app on first use.
  Future<(String, String)> app() async {
    final saved = await store.read(appKey);
    if (saved != null) {
      final j = jsonDecode(saved) as Map;
      return (j['client_id'] as String, j['client_secret'] as String);
    }
    final resp = await _http.post(Uri.parse('$_base/api/v1/apps'), body: {
      'client_name': 'Agora', 'redirect_uris': redirectUri, 'scopes': scopes.join(' '),
    });
    if (resp.statusCode != 200) throw Exception('Feed app registration failed (${resp.statusCode})');
    final j = jsonDecode(resp.body) as Map;
    final id = j['client_id'] as String, secret = j['client_secret'] as String;
    await store.write(appKey, jsonEncode({'client_id': id, 'client_secret': secret}));
    return (id, secret);
  }

  @override
  Future<void> signIn() async {
    final (id, secret) = await app();
    final t = await browser.authorizeOAuth(
      authorizationEndpoint: '$_base/oauth/authorize', tokenEndpoint: '$_base/oauth/token',
      clientId: id, clientSecret: secret, redirectUri: redirectUri, scopes: scopes);
    _token = t.accessToken;
    await store.write(tokenKey, t.accessToken);
    notifyListeners();
  }

  /// Revokes at `/oauth/revoke` (best effort) and forgets the token.
  @override
  Future<void> signOut() async {
    final t = _token;
    _token = null;
    await store.delete(tokenKey);
    notifyListeners();
    if (t == null) return;
    try {
      final (id, secret) = await app();
      await _http.post(Uri.parse('$_base/oauth/revoke'),
        body: {'client_id': id, 'client_secret': secret, 'token': t});
    } on Object {
      // best effort
    }
  }
}
