import 'package:checks/checks.dart';
import 'package:http/http.dart' as http;
import 'package:test/test.dart';
import 'package:zulip/agora/api/agora_models.dart';
import 'package:zulip/agora/api/json_http.dart';
import 'package:zulip/agora/auth/token_provider.dart';
import 'package:zulip/agora/api/agora_client.dart';

import 'fake_http.dart';

void main() {
  late FakeBackend fake;
  late AgoraClient api;

  setUp(() {
    fake = FakeBackend();
    api = fake.services().agora;
  });

  test('sends bearer token and parses account', () async {
    fake.on('GET /v1/account/me', {
      'user_id': 'u1', 'display_name': 'Alice', 'adult_confirmed': true,
      'provisioning': {'zulip': 'done', 'mastodon': 'pending'},
    });
    final me = await api.me();
    check(me.userId).equals('u1');
    check(me.adultConfirmed).isTrue();
    check(me.provisioning['mastodon']).equals('pending');
    check(fake.last('GET /v1/account/me').headers['Authorization']).equals('Bearer dev:alice');
  });

  test('confirmAge posts only the birth date, as YYYY-MM-DD', () async {
    fake.on('POST /v1/account/confirm-age', {'age_checked': true, 'adult_confirmed': false});
    await api.confirmAge(DateTime(2011, 3, 4));
    check(fake.lastBody('POST /v1/account/confirm-age')).deepEquals({'birth_date': '2011-03-04'});
  });

  test('suggestions parse why-you-match fields and pass limit', () async {
    fake.on('GET /v1/matching/suggestions', {'items': [{
      'user_id': 'u2', 'display_name': 'Bea', 'score': 0.81, 'why': 'You both use MCMC',
      'fields': ['physics'], 'cross_field': true,
      'shared_methods': ['MCMC'], 'shared_topics': <String>[],
    }]});
    final items = await api.suggestions(limit: 5);
    check(items).length.equals(1);
    check(items.single.why).equals('You both use MCMC');
    check(items.single.crossField).isTrue();
    check(items.single.sharedMethods).deepEquals(['MCMC']);
    check(fake.last('GET /v1/matching/suggestions').url.queryParameters['limit']).equals('5');
  });

  test('save and skip hit the matching routes', () async {
    fake.on('POST /v1/matching/suggestions/u2/save', {'ok': true});
    fake.on('POST /v1/matching/suggestions/u3/skip', {'ok': true});
    await api.saveSuggestion('u2');
    await api.skipSuggestion('u3');
    check(fake.requests.map((r) => r.url.path)).deepEquals([
      '/v1/matching/suggestions/u2/save', '/v1/matching/suggestions/u3/skip']);
  });

  test('sendRequest body and request lists', () async {
    fake.on('POST /v1/requests', {'id': 'r1', 'from_user_id': 'u1', 'to_user_id': 'u2',
      'note': 'hi', 'status': 'pending', 'created_at': '2026-12-05T10:00:00'});
    fake.on('GET /v1/requests/incoming', [
      {'id': 'r9', 'from_user_id': 'u5', 'to_user_id': 'u1', 'note': '', 'status': 'pending'}]);
    final r = await api.sendRequest('u2', note: 'hi');
    check(r.id).equals('r1');
    check(fake.lastBody('POST /v1/requests')).deepEquals({'to_user_id': 'u2', 'note': 'hi'});
    final inc = await api.incomingRequests();
    check(inc.single.fromUserId).equals('u5');
  });

  test('profile patch sends only set fields', () async {
    fake.on('PATCH /v1/profile/me', {'user_id': 'u1', 'display_name': 'A',
      'fields': ['biology'], 'onboarding': {'steps': <Object>[], 'completed': true, 'completeness': 0.5}});
    final p = await api.updateProfile(const ProfileUpdate(displayName: 'A', fields: ['biology']));
    check(fake.lastBody('PATCH /v1/profile/me')).deepEquals({'display_name': 'A', 'fields': ['biology']});
    check(p.onboarding!.completed).isTrue();
  });

  test('onboarding step body', () async {
    fake.on('PUT /v1/profile/onboarding', {'steps': [<String, Object?>{'step': 'basics', 'complete': true}],
      'next_step': 'research', 'completed': false, 'completeness': 0.2});
    final s = await api.saveOnboardingStep('basics', const ProfileUpdate(displayName: 'A'));
    check(s.nextStep).equals('research');
    check(fake.lastBody('PUT /v1/profile/onboarding'))
      .deepEquals({'step': 'basics', 'data': {'display_name': 'A'}, 'skip': false});
  });

  test('notifications page and groups', () async {
    fake.on('GET /v1/notifications', {'items': [<String, Object?>{'id': 'n1', 'kind': 'request.received',
      'title': 'New request', 'source': 'agora', 'read': false,
      'created_at': '2026-12-05T09:00:00'}], 'unread_count': 1, 'next_before': null});
    fake.on('GET /v1/groups', [{'id': 'g1', 'name': 'Bayes club', 'member_count': 4, 'my_role': 'owner'}]);
    final page = await api.notifications();
    check(page.unreadCount).equals(1);
    check(page.items.single.title).equals('New request');
    final groups = await api.myGroups();
    check(groups.single.myRole).equals('owner');
  });

  test('block and report', () async {
    fake.on('POST /v1/moderation/blocks/u7', {'blocked_id': 'u7'});
    fake.on('POST /v1/moderation/reports', {'id': 'rep1'});
    await api.block('u7');
    await api.report(kind: 'profile', targetId: 'u7', reason: 'spam', targetUserId: 'u7');
    check(fake.lastBody('POST /v1/moderation/reports')).deepEquals({
      'kind': 'profile', 'target_id': 'u7', 'reason': 'spam', 'details': '', 'target_user_id': 'u7'});
  });

  test('errors carry status and detail', () async {
    fake.routes['GET /v1/account/me'] = (_) => http.Response('{"detail":"nope"}', 403);
    try {
      await api.me();
      fail('expected AgoraApiException');
    } on AgoraApiException catch (e) {
      check(e.statusCode).equals(403);
      check(e.message).equals('nope');
    }
  });

  test('retries once after 401 when the token refreshes', () async {
    var calls = 0;
    fake.routes['GET /v1/account/me'] = (_) => ++calls == 1
      ? http.Response('', 401) : http.Response('{"user_id":"u1"}', 200);
    final tokens = _RefreshingTokens();
    final client = AgoraClient(JsonHttp(baseUrl: Uri.parse('http://api.test'),
      tokens: tokens, client: fake.client));
    final me = await client.me();
    check(me.userId).equals('u1');
    check(fake.requests.last.headers['Authorization']).equals('Bearer t2');
  });

  test('keycloak provider refreshes an expired token', () async {
    fake.on('POST /realms/agora/protocol/openid-connect/token',
      {'access_token': 'new', 'refresh_token': 'r2', 'expires_in': 300});
    var now = DateTime(2026, 12, 5, 10);
    final kc = KeycloakTokenProvider(issuer: 'http://id.test/realms/agora',
      clientId: 'agora-mobile', redirectUri: 'org.agora.app:/cb',
      httpClient: fake.client, clock: () => now)
      ..tokens = OidcTokens(accessToken: 'old', refreshToken: 'r1',
        expiresAt: DateTime(2026, 12, 5, 10, 5));
    check(await kc.accessToken()).equals('old');
    now = DateTime(2026, 12, 5, 10, 6);
    check(await kc.accessToken()).equals('new');
    check(fake.requests.last.bodyFields['grant_type']).equals('refresh_token');
    check(fake.requests.last.bodyFields['refresh_token']).equals('r1');
  });
}

class _RefreshingTokens extends TokenProvider {
  String token = 't1';

  @override
  Future<String?> accessToken() async => token;

  @override
  Future<bool> refresh() async {
    token = 't2';
    return true;
  }
}
