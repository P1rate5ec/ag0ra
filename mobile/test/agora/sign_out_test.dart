import 'package:checks/checks.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:material_ui/material_ui.dart';
import 'package:zulip/agora/app.dart';
import 'package:zulip/agora/auth/device_wipe.dart';
import 'package:zulip/agora/auth/token_store.dart';
import 'package:zulip/agora/push/push.dart';
import 'package:zulip/agora/screens/requests.dart' show InterviewMemory;
import 'package:zulip/agora/screens/settings.dart';
import 'package:zulip/agora/services.dart';
import 'package:zulip/agora/vault/vault_keys.dart';

import 'fake_http.dart';

/// Audit N6 (third pass): signing out must leave nothing of the member on the phone.
class _Source extends PushTokenSource {
  _Source(this.value);

  String? value;
  int deletes = 0;

  @override
  String get platform => 'android';

  @override
  Future<String?> token() async => value;

  @override
  Future<void> deleteToken() async {
    deletes++;
    value = null;
  }
}

/// What member 1 leaves on the phone before this fix: vault seed, remembered calls,
/// a feed token, the owner marker, a chat account.
MemoryTokenStore _member1Store() => MemoryTokenStore()
  ..values[VaultKeys.key] = 'AQIDBAUGBwgJCgsMDQ4PEBESExQVFhcYGRobHB0eHyA='
  ..values[InterviewMemory.key] = '[{"id":"iv1","jitsi_url":"https://meet.test/a"}]'
  ..values['agora.mastodon.token'] = 'masto-u1'
  ..values[deviceOwnerKey] = 'u1';

Widget _settings(AgoraServices s) =>
  AgoraScope(services: s, child: const MaterialApp(home: SettingsScreen()));

void main() {
  late FakeBackend fake;
  late MemoryTokenStore store;
  late _Source source;
  late AgoraServices s;

  setUp(() {
    fake = FakeBackend()
      ..on('DELETE /v1/notifications/devices', {'deleted': 1})
      ..on('POST /v1/security/sign-out-everywhere', {'ended': 3});
    fake.chat.accounts.add('zulip-u1');
    store = _member1Store();
    source = _Source('fcm-1');
    final base = fake.services();
    s = fake.services(store: store, push: PushService(agora: base.agora, source: source));
  });

  /// Member 1's seed under the owner key after the legacy key was migrated.
  final seedKey = VaultKeys.keyFor('u1');
  const seed = 'AQIDBAUGBwgJCgsMDQ4PEBESExQVFhcYGRobHB0eHyA=';

  void checkWiped({bool keptKey = true}) {
    check(store.values).deepEquals(keptKey ? {deviceOwnerKey: 'u1', seedKey: seed} : <String, String>{});
    check(fake.chat.signOuts).equals(1);
    check(fake.chat.accounts).isEmpty();
    // The device registration from an earlier app run (not this session) is removed too.
    check(fake.last('DELETE /v1/notifications/devices').url.queryParameters['token']).equals('fcm-1');
    check(source.deletes).equals(1);
  }

  Future<void> tapSignOut(WidgetTester tester, String key, {bool removeKey = false}) async {
    await tester.ensureVisible(find.byKey(Key(key)));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(Key(key)));
    await tester.pumpAndSettle();
    if (removeKey) {
      await tester.tap(find.byKey(const Key('remove-vault-key')));
      await tester.pumpAndSettle();
      expect(find.text(removeVaultKeyWarning), findsOneWidget);
    }
    await tester.tap(find.byKey(const Key('confirm-sign-out')));
    await tester.pumpAndSettle();
  }

  testWidgets('sign out asks first; cancel changes nothing', (tester) async {
    await tester.pumpWidget(_settings(s));
    await tester.tap(find.byKey(const Key('sign-out')));
    await tester.pumpAndSettle();
    expect(find.text(signOutKeepsKeyText), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    check(store.values.keys).contains(VaultKeys.key);
    check(fake.chat.signOuts).equals(0);
    check(await s.tokens.accessToken()).equals('dev:alice');
  });

  testWidgets('sign out wipes chat, push, calls and tokens; keeps the vault key for this member', (tester) async {
    await tester.pumpWidget(_settings(s));
    await tapSignOut(tester, 'sign-out');
    checkWiped();
    check(await s.tokens.accessToken()).isNull();
    check(fake.requests.where((r) => r.url.path == '/v1/security/sign-out-everywhere')).isEmpty();
  });

  testWidgets('sign out with "remove my vault key" ticked removes it too', (tester) async {
    await tester.pumpWidget(_settings(s));
    await tapSignOut(tester, 'sign-out', removeKey: true);
    checkWiped(keptKey: false);
    check(await s.tokens.accessToken()).isNull();
  });

  testWidgets('sign out everywhere warns about backups, ends server sessions first, then wipes', (tester) async {
    await tester.pumpWidget(_settings(s));
    await tester.ensureVisible(find.byKey(const Key('sign-out-everywhere')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('sign-out-everywhere')));
    await tester.pumpAndSettle();
    expect(find.text(removeVaultKeyWarning), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    await tapSignOut(tester, 'sign-out-everywhere', removeKey: true);
    final paths = fake.requests.map((r) => '${r.method} ${r.url.path}').toList();
    check(paths.indexOf('POST /v1/security/sign-out-everywhere'))
      .isLessThan(paths.indexOf('DELETE /v1/notifications/devices'));
    checkWiped(keptKey: false);
    check(await s.tokens.accessToken()).isNull();
  });

  testWidgets('sign out everywhere without ticking keeps the vault key', (tester) async {
    await tester.pumpWidget(_settings(s));
    await tapSignOut(tester, 'sign-out-everywhere');
    checkWiped();
  });

  testWidgets('sign out everywhere failing changes nothing, so the member can retry', (tester) async {
    fake.on('POST /v1/security/sign-out-everywhere', http.Response('{"detail":"down"}', 503));
    await tester.pumpWidget(_settings(s));
    await tapSignOut(tester, 'sign-out-everywhere', removeKey: true);
    expect(find.textContaining('Could not sign out everywhere'), findsOneWidget);
    check(store.values.keys).contains(VaultKeys.key);
    check(fake.chat.signOuts).equals(0);
    check(await s.tokens.accessToken()).equals('dev:alice');
  });

  test('one failing step does not stop the rest of the wipe', () async {
    fake.on('DELETE /v1/notifications/devices', http.Response('{"detail":"boom"}', 500));
    final failingChat = _FailingChat();
    final base = fake.services(store: store, push: PushService(agora: s.agora, source: source));
    final services = AgoraServices(agora: base.agora, mastodon: base.mastodon, tokens: base.tokens,
      store: store, push: base.push, chat: failingChat);
    await signOutAndWipe(services, removeVaultKey: true);
    check(store.values).isEmpty();
    check(source.deletes).equals(1);
    check(await services.tokens.accessToken()).isNull();
  });

  test('same member signs back in after a sign-out: the vault key is still there', () async {
    await signOutAndWipe(s);
    await claimDeviceFor(s, 'u1');
    final keys = VaultKeys(store, s.features);
    check(await keys.localFingerprint()).isNotNull();
    check(fake.chat.signOuts).equals(1);  // only the sign-out itself
  });

  test('another member signs in after a sign-out: member 1\'s vault key is deleted', () async {
    await signOutAndWipe(s);
    await claimDeviceFor(s, 'u2');
    check(store.values).deepEquals({deviceOwnerKey: 'u2'});
  });

  group('a different member signs in on the same phone', () {
    test('wipes the previous member, keeps the new sign-in', () async {
      store.values['agora.oidc.tokens'] = '{"access_token":"u2"}';
      await claimDeviceFor(s, 'u2', keep: {'agora.oidc.tokens'});
      check(store.values).deepEquals({'agora.oidc.tokens': '{"access_token":"u2"}', deviceOwnerKey: 'u2'});
      check(fake.chat.signOuts).equals(1);
    });

    test('same member: nothing is wiped (seed moves under the owner key)', () async {
      await claimDeviceFor(s, 'u1');
      check(store.values[seedKey]).equals(seed);
      check(store.values.keys).contains('agora.mastodon.token');
      check(fake.chat.signOuts).equals(0);
    });

    test('app upgrade: no owner marker yet, the returning member keeps vault seed, chats and feed', () async {
      store.values.remove(deviceOwnerKey);
      await claimDeviceFor(s, 'u1');
      check(store.values[deviceOwnerKey]).equals('u1');
      check(store.values[seedKey]).equals(seed);
      check(store.values.keys).contains('agora.mastodon.token');
      check(store.values.keys).contains(InterviewMemory.key);
      check(fake.chat.signOuts).equals(0);
      check(fake.chat.accounts).isNotEmpty();
    });

    test('fresh phone: only the owner is recorded', () async {
      store.values.clear();
      await claimDeviceFor(s, 'u2');
      check(store.values).deepEquals({deviceOwnerKey: 'u2'});
      check(fake.chat.signOuts).equals(0);
    });

    testWidgets('the gate wipes before showing anything', (tester) async {
      fake
        ..on('GET /v1/account/me', {'user_id': 'u2', 'age_checked': true})
        ..on('GET /v1/profile/onboarding', {'completed': true})
        ..on('GET /v1/feed/home', {'items': <Object>[], 'feed_linked': true});
      await tester.pumpWidget(AgoraApp(services: s, chats: const Text('CHATS')));
      await tester.pumpAndSettle();
      check(store.values).deepEquals({deviceOwnerKey: 'u2'});
      check(fake.chat.accounts).isEmpty();
    });

    testWidgets('upgrade: the gate keeps a returning member\'s data', (tester) async {
      store.values.remove(deviceOwnerKey);
      fake
        ..on('GET /v1/account/me', {'user_id': 'u1', 'age_checked': true})
        ..on('GET /v1/profile/onboarding', {'completed': true})
        ..on('GET /v1/feed/home', {'items': <Object>[], 'feed_linked': true});
      await tester.pumpWidget(AgoraApp(services: s, chats: const Text('CHATS')));
      await tester.pumpAndSettle();
      check(store.values[seedKey]).equals(seed);
      check(fake.chat.accounts).isNotEmpty();
    });
  });

  group('sign in again inside the app (review R6)', () {
    test('same member: carry on', () async {
      fake.on('GET /v1/account/me', {'user_id': 'u1', 'age_checked': true});
      check(await confirmSameMember(s)).isTrue();
      check(await s.tokens.accessToken()).equals('dev:alice');
    });

    test('a different member: signed out, owner\'s vault seed kept for the owner', () async {
      fake.on('GET /v1/account/me', {'user_id': 'u2', 'age_checked': true});
      check(await confirmSameMember(s)).isFalse();
      check(await s.tokens.accessToken()).isNull();
      check(store.values).deepEquals({deviceOwnerKey: 'u1', seedKey: seed});
      check(fake.chat.signOuts).equals(1);
    });
  });
}

class _FailingChat implements ChatSessions {
  @override
  Future<void> signOutAll() async => throw StateError('chat store unavailable');
}
