import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import 'oidc_browser.dart';
import 'token_store.dart';

/// Supplies the bearer token sent to our API.
///
/// One login token from Keycloak is used by the Agora API (spec: "The phone app
/// uses one login token from Keycloak and calls each backend directly").
/// Zulip and Mastodon sessions are derived from the same login; see
/// `lib/agora/auth/README.md`.
abstract class TokenProvider extends ChangeNotifier {
  /// The current access token, or null when signed out.
  Future<String?> accessToken();

  /// Called after a 401; return true if a fresh token was obtained.
  Future<bool> refresh() async => false;

  /// Loads a saved session (secure storage). Returns true when signed in.
  Future<bool> restore() async => (await accessToken()) != null;

  /// True when this provider needs an interactive sign-in screen.
  bool get interactive => false;

  /// Interactive sign-in (browser). No-op for providers that cannot.
  Future<void> signIn() async {}

  /// Sign in again, typing credentials even when the identity provider still
  /// has a session (`prompt=login`, `max_age=0`), so the new token carries a
  /// fresh `auth_time`. Needed before sensitive changes such as replacing a
  /// vault key (server: vault/reauth.py). Default: same as [signIn].
  Future<void> signInAgain() => signIn();

  Future<void> signOut() async {}
}

/// Fixed token for local development (`AGORA_AUTH_MODE=dev`).
class DevTokenProvider extends TokenProvider {
  DevTokenProvider(this.token);

  String? token;

  @override
  Future<String?> accessToken() async =>
    (token == null || token!.isEmpty) ? null : token;

  @override
  Future<void> signOut() async {
    token = null;
    notifyListeners();
  }
}

/// Tokens returned by Keycloak's token endpoint.
class OidcTokens {
  const OidcTokens({required this.accessToken, this.refreshToken, this.idToken, this.expiresAt});

  factory OidcTokens.fromJson(Map<String, Object?> json, DateTime now) {
    final expiresIn = json['expires_in'];
    final expiresAt = json['expires_at'];
    return OidcTokens(
      accessToken: json['access_token'] as String,
      refreshToken: json['refresh_token'] as String?,
      idToken: json['id_token'] as String?,
      expiresAt: expiresAt is String ? DateTime.tryParse(expiresAt)
        : expiresIn is num ? now.add(Duration(seconds: expiresIn.toInt())) : null);
  }

  final String accessToken;
  final String? refreshToken;
  final String? idToken;
  final DateTime? expiresAt;

  /// Storage form (absolute expiry, not `expires_in`).
  Map<String, Object?> toJson() => {
    'access_token': accessToken,
    'refresh_token': ?refreshToken,
    'id_token': ?idToken,
    'expires_at': ?expiresAt?.toUtc().toIso8601String(),
  };
}

/// Keycloak OpenID Connect provider for the public `agora-mobile` client
/// (infra/keycloak/agora-realm.json: public client, standard flow, PKCE S256,
/// redirect `org.agora.app:/oauth2redirect`).
///
/// - [signIn]: authorization code + PKCE in the system browser through
///   [OidcBrowser] (flutter_appauth in the app, a fake in tests).
/// - Tokens are persisted in [TokenStore] (flutter_secure_storage in the app:
///   Keychain on iOS, EncryptedSharedPreferences/Keystore on Android).
/// - [refresh]: refresh grant over plain HTTP against
///   `<issuer>/protocol/openid-connect/token`, 30 s before expiry or after a 401.
/// - [signOut]: clears storage and ends the Keycloak session (RP-initiated logout).
class KeycloakTokenProvider extends TokenProvider {
  KeycloakTokenProvider({
    required this.issuer,
    required this.clientId,
    required this.redirectUri,
    http.Client? httpClient,
    DateTime Function()? clock,
    TokenStore? store,
    this.browser,
  }) : _http = httpClient ?? http.Client(), _clock = clock ?? DateTime.now,
       store = store ?? MemoryTokenStore();

  final String issuer;
  final String clientId;
  final String redirectUri;
  final TokenStore store;
  final OidcBrowser? browser;
  final http.Client _http;
  final DateTime Function() _clock;
  /// Current tokens. Setting this is in-memory only (tests, or tokens from
  /// another flow); [signIn] and [refresh] persist to [store].
  OidcTokens? tokens;
  Future<bool>? _refreshing;

  static const scopes = ['openid', 'profile', 'email'];
  static const storeKey = 'agora.oidc.tokens';

  Uri get tokenEndpoint => Uri.parse('$issuer/protocol/openid-connect/token');

  Uri authorizationUrl({required String codeChallenge, required String state}) =>
    Uri.parse('$issuer/protocol/openid-connect/auth').replace(queryParameters: {
      'client_id': clientId,
      'redirect_uri': redirectUri,
      'response_type': 'code',
      'scope': scopes.join(' '),
      'code_challenge': codeChallenge,
      'code_challenge_method': 'S256',
      'state': state,
    });


  @override
  bool get interactive => true;

  Future<void> _set(OidcTokens? t) async {
    tokens = t;
    if (t == null) {
      await store.delete(storeKey);
    } else {
      await store.write(storeKey, jsonEncode(t.toJson()));
    }
    notifyListeners();
  }

  @override
  Future<bool> restore() async {
    final raw = await store.read(storeKey);
    if (raw == null) return false;
    try {
      tokens = OidcTokens.fromJson(
        (jsonDecode(raw) as Map).cast<String, Object?>(), _clock());
    } on Object {
      await store.delete(storeKey);
      return false;
    }
    return (await accessToken()) != null;
  }

  @override
  Future<void> signIn() async {
    final b = browser;
    if (b == null) throw StateError('no OIDC browser configured');
    await _set(await b.authorize(
      issuer: issuer, clientId: clientId, redirectUri: redirectUri, scopes: scopes));
  }

  @override
  Future<void> signInAgain() async {
    final b = browser;
    if (b == null) throw StateError('no OIDC browser configured');
    await _set(await b.authorize(issuer: issuer, clientId: clientId,
      redirectUri: redirectUri, scopes: scopes, freshLogin: true));
  }

  @override
  Future<String?> accessToken() async {
    final t = tokens;
    if (t == null) return null;
    final exp = t.expiresAt;
    if (exp != null && _clock().isAfter(exp.subtract(const Duration(seconds: 30)))) {
      if (!await refresh()) return null;
    }
    return tokens?.accessToken;
  }

  Future<void> exchangeCode(String code, String codeVerifier) async {
    await _set(await _post({
      'grant_type': 'authorization_code',
      'code': code,
      'code_verifier': codeVerifier,
      'redirect_uri': redirectUri,
      'client_id': clientId,
    }));
  }

  /// One refresh at a time; concurrent callers share it.
  @override
  Future<bool> refresh() => _refreshing ??= _refresh().whenComplete(() => _refreshing = null);

  Future<bool> _refresh() async {
    final rt = tokens?.refreshToken;
    if (rt == null) return false;
    try {
      final next = await _post({
        'grant_type': 'refresh_token', 'refresh_token': rt, 'client_id': clientId});
      // Keycloak may omit a new refresh token; keep the old one then.
      await _set(OidcTokens(accessToken: next.accessToken,
        refreshToken: next.refreshToken ?? rt, idToken: next.idToken ?? tokens?.idToken,
        expiresAt: next.expiresAt));
      return true;
    } on Exception {
      await _set(null);
      return false;
    }
  }

  @override
  Future<void> signOut() async {
    final idToken = tokens?.idToken;
    await _set(null);
    try {
      await browser?.endSession(issuer: issuer, idToken: idToken, redirectUri: redirectUri);
    } on Object {
      // Local sign-out already happened; a failed browser logout is not fatal.
    }
  }

  Future<OidcTokens> _post(Map<String, String> form) async {
    final resp = await _http.post(tokenEndpoint, body: form);
    if (resp.statusCode != 200) {
      throw Exception('token endpoint returned ${resp.statusCode}');
    }
    return OidcTokens.fromJson(
      (jsonDecode(resp.body) as Map).cast<String, Object?>(), _clock());
  }
}
