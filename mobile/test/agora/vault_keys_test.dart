import 'dart:convert';

import 'package:checks/checks.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:material_ui/material_ui.dart';
import 'package:zulip/agora/api/agora_client.dart';
import 'package:zulip/agora/api/json_http.dart';
import 'package:zulip/agora/api/mastodon.dart';
import 'package:zulip/agora/auth/device_wipe.dart';
import 'package:zulip/agora/auth/token_provider.dart';
import 'package:zulip/agora/auth/token_store.dart';
import 'package:zulip/agora/features/vault_key_change.dart';
import 'package:zulip/agora/features/vault_screen.dart';
import 'package:zulip/agora/services.dart';
import 'package:zulip/agora/vault/vault_fingerprint.dart';
import 'package:zulip/agora/vault/vault_keys.dart';

import 'fake_http.dart';

// Shared vectors: services/agora/modules/vault/keys.py and web/src/lib/vault/__tests__/fingerprint.test.ts.
const keyA = '3p8bXbLCQqQfE5zBQnqWJdB3KqC8Z3d8Fh3n5r0uVnE=';
const keyB = 'hSDwCYkwp1R0i33ctD73Wg2/Og0mOBr066SpjqqbTmo=';
const fpA = '2d915ae6bf4974da83dfcd53734f48dc9a573508a14776d490f6adddf6bd325c';
const fpB = '67e1fefb7971358fe2060c299cd3a3d6e49f5cf36a796e7152a780c51d6e5f8e';

http.Response jsonResp(int status, Object body) =>
  http.Response(jsonEncode(body), status, headers: {'content-type': 'application/json'});

void main() {
  test('fingerprints match the Python and web reference', () {
    check(vaultFingerprint(keyA)).equals(fpA);
    check(vaultFingerprint(keyB)).equals(fpB);
    check(formatFingerprint('2d915ae6bf4974da', groups: 2)).equals('2d91 5ae6');
    check(formatFingerprint(fpA)).equals(
      '2d91 5ae6 bf49 74da 83df cd53 734f 48dc 9a57 3508 a147 76d4 90f6 addd f6bd 325c');
  });

  test('safety number is the same for both people', () {
    const want = '02709 41520 17184 63994 33118 49953 42558 29602 29818 91667 30289 74096';
    check(vaultSafetyNumber(keyA, keyB)).equals(want);
    check(vaultSafetyNumber(keyB, keyA)).equals(want);
  });

  group('replacing a key', () {
    late FakeBackend fake;
    late MemoryTokenStore store;
    late VaultKeys keys;

    setUp(() {
      fake = FakeBackend();
      store = MemoryTokenStore();
      keys = VaultKeys(store, fake.services().features);
    });

    test('409: nothing stored, current fingerprint surfaced; replace sends expected_fingerprint', () async {
      var calls = 0;
      fake.routes['PUT /v1/vault/keys/me'] = (req) {
        calls++;
        final body = jsonDecode(req.body) as Map;
        if (body['expected_fingerprint'] != fpA) {
          return jsonResp(409, {'detail': {'code': 'key_exists', 'message': 'You already have a vault key.',
            'current_fingerprint': fpA}});
        }
        return {'fingerprint': vaultFingerprint(body['public_key'] as String), 'replaced': true};
      };
      late VaultKeyExists exists;
      try {
        await keys.identity();
        fail('expected VaultKeyExists');
      } on VaultKeyExists catch (e) {
        exists = e;
      }
      check(exists.currentFingerprint).equals(fpA);
      check(store.values[VaultKeys.key]).isNull();
      final id = await keys.replace(exists.pending, exists.currentFingerprint!);
      check(calls).equals(2);
      check(fake.lastBody('PUT /v1/vault/keys/me'))
        .deepEquals({'public_key': id.publicKeyB64, 'expected_fingerprint': fpA});
      check(store.values[VaultKeys.key]).isNotNull();
      check(await keys.localFingerprint()).equals(vaultFingerprint(id.publicKeyB64));
    });

    test('401 reauth_required becomes VaultReauthRequired; key not stored', () async {
      fake.routes['PUT /v1/vault/keys/me'] = (req) => jsonResp(401, {'detail': {
        'code': 'reauth_required', 'max_age': 300, 'message': 'Sign in again.'}});
      final pending = (await keys.identity().then<Object>((v) => v, onError: (Object e) => e));
      check(pending).isA<VaultReauthRequired>();
      check(store.values[VaultKeys.key]).isNull();
    });
  });

  testWidgets('vault screen: replace asks for a fresh sign-in on 401, then retries', (tester) async {
    final fake = FakeBackend();
    final tokens = _ReauthTokens();
    fake
      ..on('GET /v1/vault/entries', <Object>[])
      ..routes['PUT /v1/vault/keys/me'] = (req) {
        final body = jsonDecode(req.body) as Map;
        if (body['expected_fingerprint'] != fpA) {
          return jsonResp(409, {'detail': {'code': 'key_exists', 'message': 'exists', 'current_fingerprint': fpA}});
        }
        if (tokens.again == 0) return jsonResp(401, {'detail': {'code': 'reauth_required', 'max_age': 300}});
        return {'replaced': true};
      };
    final s = AgoraServices(tokens: tokens,
      agora: AgoraClient(JsonHttp(baseUrl: Uri.parse('http://api.test'), tokens: tokens, client: fake.client)),
      mastodon: MastodonClient(JsonHttp(baseUrl: Uri.parse('http://social.test'), tokens: tokens, client: fake.client)));
    await tester.pumpWidget(AgoraScope(services: s, child: const MaterialApp(home: VaultScreen())));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 300)));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Replace'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Replace key'));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 300)));
    await tester.pumpAndSettle();
    check(find.text(vaultReauthText).evaluate()).isNotEmpty();
    await tester.tap(find.widgetWithText(FilledButton, 'Sign in again'));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 300)));
    await tester.pumpAndSettle();
    check(tokens.again).equals(1);
    check(find.text('This phone\'s vault key').evaluate()).isNotEmpty();
  });

  testWidgets('vault screen: sign in again as a different member aborts the replace and signs out (review R6)',
      (tester) async {
    final fake = FakeBackend();
    final tokens = _ReauthTokens();
    final store = MemoryTokenStore()..values[deviceOwnerKey] = 'u1';
    var puts = 0;
    fake
      ..on('GET /v1/vault/entries', <Object>[])
      ..on('GET /v1/account/me', {'user_id': 'u2', 'age_checked': true})
      ..on('DELETE /v1/notifications/devices', {'deleted': 0})
      ..routes['PUT /v1/vault/keys/me'] = (req) {
        puts++;
        final body = jsonDecode(req.body) as Map;
        if (body['expected_fingerprint'] != fpA) {
          return jsonResp(409, {'detail': {'code': 'key_exists', 'message': 'exists', 'current_fingerprint': fpA}});
        }
        if (tokens.again == 0) return jsonResp(401, {'detail': {'code': 'reauth_required', 'max_age': 300}});
        return {'replaced': true};
      };
    final s = AgoraServices(tokens: tokens, store: store, chat: fake.chat,
      agora: AgoraClient(JsonHttp(baseUrl: Uri.parse('http://api.test'), tokens: tokens, client: fake.client)),
      mastodon: MastodonClient(JsonHttp(baseUrl: Uri.parse('http://social.test'), tokens: tokens, client: fake.client)));
    await tester.pumpWidget(AgoraScope(services: s, child: const MaterialApp(home: VaultScreen())));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 300)));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Replace'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Replace key'));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 300)));
    await tester.pumpAndSettle();
    final before = puts;
    await tester.tap(find.widgetWithText(FilledButton, 'Sign in again'));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 300)));
    await tester.pumpAndSettle();
    check(tokens.again).equals(1);
    check(puts).equals(before);  // no replace under the other member's token
    check(tokens.signOuts).equals(1);
    check(store.values[deviceOwnerKey]).equals('u1');
    check(find.text(differentMemberText).evaluate()).isNotEmpty();
  });

  testWidgets('vault screen: shows the existing key warning with its fingerprint, then this phone\'s key',
      (tester) async {
    final fake = FakeBackend();
    fake
      ..on('GET /v1/vault/entries', <Object>[])
      ..routes['PUT /v1/vault/keys/me'] = (req) {
        final body = jsonDecode(req.body) as Map;
        if (body['expected_fingerprint'] != fpA) {
          return jsonResp(409, {'detail': {'code': 'key_exists', 'message': 'exists', 'current_fingerprint': fpA}});
        }
        return {'replaced': true};
      };
    final s = fake.services();
    await tester.pumpWidget(AgoraScope(services: s, child: const MaterialApp(home: VaultScreen())));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 300)));
    await tester.pumpAndSettle();
    check(find.text('Your account has a vault key from another device').evaluate()).isNotEmpty();
    check(find.textContaining('2d91 5ae6 bf49 74da').evaluate()).isNotEmpty();
    await tester.tap(find.text('Replace'));
    await tester.pumpAndSettle();
    check(find.text('Replace your vault key?').evaluate()).isNotEmpty();
    await tester.tap(find.text('Replace key'));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 300)));
    await tester.pumpAndSettle();
    check(fake.lastBody('PUT /v1/vault/keys/me')['expected_fingerprint']).equals(fpA);
    check(find.text('This phone\'s vault key').evaluate()).isNotEmpty();
    check(find.text('Your account has a vault key from another device').evaluate()).isEmpty();
  });
}

class _ReauthTokens extends TokenProvider {
  int again = 0;

  @override
  Future<String?> accessToken() async => 'dev:alice';

  int signOuts = 0;

  @override
  Future<void> signInAgain() async => again++;

  @override
  Future<void> signOut() async => signOuts++;
}
