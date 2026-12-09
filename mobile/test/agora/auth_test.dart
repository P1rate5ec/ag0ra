import 'dart:convert';

import 'package:checks/checks.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:zulip/agora/api/agora_client.dart';
import 'package:zulip/agora/api/json_http.dart';
import 'package:zulip/agora/api/mastodon.dart';
import 'package:zulip/agora/app.dart';
import 'package:zulip/agora/screens/home_feed.dart';
import 'package:zulip/agora/auth/mastodon_token_provider.dart';
import 'package:zulip/agora/auth/oidc_browser.dart';
import 'package:zulip/agora/auth/token_provider.dart';
import 'package:zulip/agora/auth/token_store.dart';
import 'package:zulip/agora/services.dart';

import 'fake_http.dart';

class FakeBrowser implements OidcBrowser {
  int authorizeCalls = 0;
  bool? lastFreshLogin;
  int endCalls = 0;
  String? endedIdToken;
  List<String>? scopes;
  OidcTokens result = OidcTokens(accessToken: 'a1', refreshToken: 'r1', idToken: 'id1',
    expiresAt: DateTime(2026, 12, 5, 11));

  @override
  Future<OidcTokens> authorize({required String issuer, required String clientId,
      required String redirectUri, required List<String> scopes, bool freshLogin = false}) async {
    authorizeCalls++;
    lastFreshLogin = freshLogin;
    this.scopes = scopes;
    return result;
  }

  String? oauthClientSecret;
  String? oauthAuthorizationEndpoint;

  @override
  Future<OidcTokens> authorizeOAuth({required String authorizationEndpoint,
      required String tokenEndpoint, required String clientId, String? clientSecret,
      required String redirectUri, required List<String> scopes}) async {
    oauthClientSecret = clientSecret;
    oauthAuthorizationEndpoint = authorizationEndpoint;
    return const OidcTokens(accessToken: 'masto-token');
  }

  @override
  Future<void> endSession({required String issuer, String? idToken, required String redirectUri}) async {
    endCalls++;
    endedIdToken = idToken;
  }
}

void main() {
  late FakeBackend fake;
  late MemoryTokenStore store;
  late FakeBrowser browser;
  var now = DateTime(2026, 12, 5, 10);

  KeycloakTokenProvider provider() => KeycloakTokenProvider(
    issuer: 'http://id.test/realms/agora', clientId: 'agora-mobile',
    redirectUri: 'org.agora.app:/oauth2redirect', httpClient: fake.client,
    clock: () => now, store: store, browser: browser);

  setUp(() {
    fake = FakeBackend();
    store = MemoryTokenStore();
    browser = FakeBrowser();
    now = DateTime(2026, 12, 5, 10);
  });

  test('signIn uses the browser, persists tokens, restore reads them back', () async {
    final kc = provider();
    check(await kc.restore()).isFalse();
    await kc.signIn();
    check(browser.scopes!).deepEquals(['openid', 'profile', 'email']);
    check(await kc.accessToken()).equals('a1');
    final saved = jsonDecode(store.values['agora.oidc.tokens']!) as Map;
    check(saved['refresh_token']).equals('r1');
    check(saved['expires_at'] as String).startsWith('2026-12-05');

    final again = provider();
    check(await again.restore()).isTrue();
    check(await again.accessToken()).equals('a1');
  });

  test('signInAgain forces the login form (fresh auth_time for vault key changes)', () async {
    final kc = provider();
    await kc.signIn();
    check(browser.lastFreshLogin).equals(false);
    await kc.signInAgain();
    check(browser.lastFreshLogin).equals(true);
    check(browser.authorizeCalls).equals(2);
    check(await kc.accessToken()).equals('a1');
  });

  test('refresh keeps the old refresh token when Keycloak omits one, and persists', () async {
    fake.on('POST /realms/agora/protocol/openid-connect/token',
      {'access_token': 'a2', 'expires_in': 300});
    final kc = provider();
    await kc.signIn();
    now = DateTime(2026, 12, 5, 11, 1);
    check(await kc.accessToken()).equals('a2');
    final saved = jsonDecode(store.values['agora.oidc.tokens']!) as Map;
    check(saved['access_token']).equals('a2');
    check(saved['refresh_token']).equals('r1');
    check(saved['id_token']).equals('id1');
  });

  test('failed refresh signs out and clears storage', () async {
    fake.routes['POST /realms/agora/protocol/openid-connect/token'] =
      (_) => http401();
    final kc = provider();
    await kc.signIn();
    now = DateTime(2026, 12, 5, 12);
    check(await kc.accessToken()).isNull();
    check(store.values).isEmpty();
  });

  test('signOut clears storage and ends the Keycloak session', () async {
    final kc = provider();
    await kc.signIn();
    var notified = 0;
    kc.addListener(() => notified++);
    await kc.signOut();
    check(store.values).isEmpty();
    check(browser.endedIdToken).equals('id1');
    check(notified).isGreaterThan(0);
    check(await kc.accessToken()).isNull();
  });

  test('authorization URL carries PKCE S256 and the agora-mobile client', () {
    final u = provider().authorizationUrl(codeChallenge: 'ch', state: 'st');
    check(u.path).equals('/realms/agora/protocol/openid-connect/auth');
    check(u.queryParameters['client_id']).equals('agora-mobile');
    check(u.queryParameters['code_challenge_method']).equals('S256');
    check(u.queryParameters['redirect_uri']).equals('org.agora.app:/oauth2redirect');
  });

  test('Mastodon: registers the app once, signs in via OAuth, persists, revokes on sign-out', () async {
    var apps = 0;
    fake
      ..routes['POST /api/v1/apps'] = ((_) { apps++; return {'client_id': 'cid', 'client_secret': 'sec'}; })
      ..on('POST /oauth/revoke', <String, Object?>{});
    MastodonTokenProvider mk() => MastodonTokenProvider(baseUrl: Uri.parse('http://social.test/'),
      store: store, browser: browser, httpClient: fake.client);
    final m = mk();
    check(await m.restore()).isFalse();
    await m.signIn();
    check(await m.accessToken()).equals('masto-token');
    check(browser.oauthClientSecret).equals('sec');
    check(browser.oauthAuthorizationEndpoint).equals('http://social.test/oauth/authorize');
    check(fake.last('POST /api/v1/apps').bodyFields['scopes']).equals('read write follow push');
    final again = mk();
    check(await again.restore()).isTrue();
    await again.signIn();
    check(apps).equals(1);
    await again.signOut();
    check(fake.last('POST /oauth/revoke').bodyFields['token']).equals('masto-token');
    check(store.values.containsKey(MastodonTokenProvider.tokenKey)).isFalse();
  });

  testWidgets('gate shows sign-in when OIDC has no session, then proceeds', (tester) async {
    fake
      ..on('GET /v1/account/me', {'user_id': 'u1', 'adult_confirmed': true})
      ..on('GET /v1/profile/onboarding', {'completed': true})
      ..on('GET /v1/feed/home', {'items': <Object>[], 'feed_linked': true});
    final kc = provider();
    final services = AgoraServices(tokens: kc, store: store,
      agora: AgoraClient(JsonHttp(baseUrl: Uri.parse('http://api.test'), tokens: kc, client: fake.client)),
      mastodon: MastodonClient(JsonHttp(baseUrl: Uri.parse('http://social.test'), tokens: kc, client: fake.client)));
    await tester.pumpWidget(AgoraApp(services: services, chats: const Text('chats')));
    await tester.pumpAndSettle();
    expect(find.text('Sign in or create an account'), findsOneWidget);
    await tester.tap(find.text('Sign in or create an account'));
    await tester.pumpAndSettle();
    check(browser.authorizeCalls).equals(1);
    check(fake.last('GET /v1/account/me').headers['Authorization']).equals('Bearer a1');
    expect(find.byType(NavigationBar), findsOneWidget);

    // Signing out elsewhere returns to the sign-in screen.
    await kc.signOut();
    await tester.pumpAndSettle();
    expect(find.text('Sign in or create an account'), findsOneWidget);
  });

  testWidgets('Home reads through Agora; a like asks for the feed token first', (tester) async {
    fake
      ..on('POST /api/v1/apps', {'client_id': 'cid', 'client_secret': 'sec'})
      ..on('GET /v1/feed/home', {'feed_linked': true, 'items': [
        {'id': 's1', 'account_id': 'a1', 'text': 'Hello', 'favourites': 0,
         'author': {'user_id': 'u2', 'display_name': 'Bob'}}]})
      ..on('POST /api/v1/statuses/s1/favourite', statusJson('s1', favourited: true));
    final base = fake.services();
    final mt = MastodonTokenProvider(baseUrl: Uri.parse('http://social.test'),
      store: store, browser: browser, httpClient: fake.client);
    final services = AgoraServices(agora: base.agora, tokens: base.tokens, mastodonTokens: mt,
      mastodon: MastodonClient(JsonHttp(baseUrl: Uri.parse('http://social.test'), tokens: mt, client: fake.client)));
    await tester.pumpWidget(AgoraScope(services: services,
      child: const MaterialApp(home: Scaffold(body: HomeFeedScreen()))));
    await tester.pumpAndSettle();
    // The list comes from Agora's API with the Agora token, never from the feed engine.
    check(fake.last('GET /v1/feed/home').headers['Authorization']).equals('Bearer dev:alice');
    check(fake.requests.where((r) => r.url.path == '/api/v1/timelines/home')).isEmpty();
    expect(find.text('Bob'), findsOneWidget);
    await tester.tap(find.byTooltip('Like'));
    await tester.pumpAndSettle();
    check(fake.last('POST /api/v1/statuses/s1/favourite').headers['Authorization']).equals('Bearer masto-token');
    expect(find.byTooltip('Unlike'), findsOneWidget);
  });
}
