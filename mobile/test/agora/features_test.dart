import 'dart:convert';

import 'package:checks/checks.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:zulip/agora/auth/token_store.dart';
import 'package:zulip/agora/features/features_client.dart';
import 'package:zulip/agora/features/features_hub.dart';
import 'package:zulip/agora/features/launch_features.dart';
import 'package:zulip/agora/features/vault_screen.dart';
import 'package:zulip/agora/services.dart';
import 'package:zulip/agora/vault/vault_crypto.dart';
import 'package:zulip/agora/vault/vault_keys.dart';

import 'fake_http.dart';

Widget host(AgoraServices s, Widget child) =>
  AgoraScope(services: s, child: MaterialApp(home: child));

void main() {
  late FakeBackend fake;
  late FeaturesClient c;

  setUp(() {
    fake = FakeBackend();
    c = fake.services().features;
  });

  test('Over My Shoulder: request, on-call, accept returns the rear-camera Jitsi room', () async {
    fake
      ..on('POST /v1/overmyshoulder/requests', {'id': 'h1', 'state': 'dispatching',
        'instrument': 'confocal', 'problem': 'no signal',
        'notices': {'privacy': 'Do not show patient data.'}})
      ..on('POST /v1/overmyshoulder/helper/on-call', {'on_call': true})
      ..on('POST /v1/overmyshoulder/requests/h1/accept', {'id': 'h1', 'state': 'matched',
        'session': {'provider': 'jitsi', 'room': 'oms-h1', 'url': 'https://meet.test/oms-h1#config',
          'camera_hint': 'rear', 'recording_allowed': false}});
    final r = await c.requestHelp(instrument: 'confocal', problem: 'no signal');
    check(r.notices).deepEquals(['Do not show patient data.']);
    check(fake.lastBody('POST /v1/overmyshoulder/requests'))
      .deepEquals({'instrument': 'confocal', 'problem': 'no signal', 'urgency': 'normal'});
    await c.setOnCall(120);
    check(fake.lastBody('POST /v1/overmyshoulder/helper/on-call')).deepEquals({'minutes': 120});
    final s = await c.acceptHelp('h1');
    check(s.url).equals('https://meet.test/oms-h1#config');
    check(s.cameraHint).equals('rear');
  });

  test('Second Opinion, Missing Piece, Collision, Assists, Front Desk, Cold Read payloads', () async {
    fake
      ..on('POST /v1/secondopinion/escalations', {'id': 'e1'})
      ..on('POST /v1/missingpiece/requests/m1/respond', {'status': 'helping'})
      ..on('GET /v1/matching/collision/current', {'opted_in': true, 'collision': {
        'week': '2026-W49', 'user_id': 'u7', 'display_name': 'Kim', 'bridge': 'Both model diffusion', 'score': 0.4}})
      ..on('GET /v1/assists/user/u7', {'user_id': 'u7', 'count': 3, 'by_kind': {'code': 2, 'data': 1}})
      ..on('POST /v1/frontdesk/desks/d1/questions/q1/answer', {'status': 'answered'})
      ..on('POST /v1/coldread/reads/a1/open', {'assignment_id': 'a1', 'title': 'T', 'text': 'Abstract',
        'window_seconds': 60})
      ..on('POST /v1/coldread/reads/a1/answer', {'ok': true});
    check(await c.askSecondOpinion('Is this p-value right?', groupId: 'g1')).equals('e1');
    check(fake.lastBody('POST /v1/secondopinion/escalations'))
      .deepEquals({'question': 'Is this p-value right?', 'context_kind': 'other', 'group_id': 'g1'});
    check(await c.respondMissingPiece('m1', 'help')).equals('helping');
    final col = await c.collision();
    check(col.displayName).equals('Kim');
    check(col.bridge).equals('Both model diffusion');
    check((await c.assistsFor('u7')).byKind).deepEquals({'code': 2, 'data': 1});
    await c.answerDeskQuestion('d1', 'q1', 'See section 3.');
    check(fake.lastBody('POST /v1/frontdesk/desks/d1/questions/q1/answer'))
      .deepEquals({'text': 'See section 3.', 'save_as_note': false, 'publish': false});
    final o = await c.openColdRead('a1');
    check(o.windowSeconds).equals(60);
    check(fake.lastBody('POST /v1/coldread/reads/a1/open')).deepEquals({'ack_confidentiality': true});
  });

  test('vault keys: created once, public key registered, seed kept in the store', () async {
    fake.on('PUT /v1/vault/keys/me', {'ok': true});
    final store = MemoryTokenStore();
    final keys = VaultKeys(store, c);
    final a = await keys.identity();
    final b = await keys.identity();
    check(b.publicKeyB64).equals(a.publicKeyB64);
    check(fake.requests.where((r) => r.url.path == '/v1/vault/keys/me')).length.equals(1);
    check(fake.lastBody('PUT /v1/vault/keys/me')).deepEquals({'public_key': a.publicKeyB64});
    check(store.values[VaultKeys.key]).isNotNull();
  });

  testWidgets('vault: create encrypts on the phone; server never sees the plaintext', (tester) async {
    fake
      ..on('PUT /v1/vault/keys/me', {'ok': true})
      ..on('GET /v1/vault/entries', <Object>[])
      ..on('POST /v1/vault/entries', {'id': 'v1', 'sha256': 'x'});
    final s = fake.services();
    await tester.pumpWidget(host(s, const VaultScreen()));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 300)));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('New entry'));
    await tester.pumpAndSettle();
    await tester.enterText(find.widgetWithText(TextField, 'Title (encrypted)'), 'Plan B');
    await tester.enterText(find.widgetWithText(TextField, 'Idea (encrypted on this phone)'), 'graphene ink');
    await tester.tap(find.text('Encrypt and save'));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 500)));
    await tester.pumpAndSettle();
    final raw = fake.last('POST /v1/vault/entries').body;
    check(raw.contains('graphene')).isFalse();
    check(raw.contains('Plan B')).isFalse();
    final body = (jsonDecode(raw) as Map).cast<String, Object?>();
    check(body['sha256']).equals(await sha256Hex(utf8.encode('graphene ink')));
    // The owner can decrypt it with the key kept on the device.
    final me = await VaultIdentity.fromSeed(unb64(s.store is MemoryTokenStore
      ? (s.store as MemoryTokenStore).values[VaultKeys.key]! : ''));
    final k = await unwrapKey((body['owner_wrapped_key'] as Map).cast(), me);
    check(utf8.decode(await decryptEntry(body['ciphertext'] as String, body['nonce'] as String, k)))
      .equals('graphene ink');
  });

  testWidgets('Cold Read hides the text after the 60-second window', (tester) async {
    fake
      ..on('POST /v1/coldread/reads/a1/open', {'assignment_id': 'a1', 'title': 'T',
        'text': 'The abstract text', 'window_seconds': 60})
      ..on('POST /v1/coldread/reads/a1/answer', {'ok': true});
    await tester.pumpWidget(host(fake.services(), const ColdReadScreen(assignmentId: 'a1')));
    await tester.tap(find.text('Start reading'));
    await tester.pumpAndSettle();
    expect(find.text('The abstract text'), findsOneWidget);
    expect(find.text('60 s'), findsOneWidget);
    await tester.pump(const Duration(seconds: 30));
    expect(find.text('30 s'), findsOneWidget);
    await tester.pump(const Duration(seconds: 31));
    expect(find.text('The abstract text'), findsNothing);
    await tester.enterText(find.widgetWithText(TextField, 'What is it about?'), 'diffusion');
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    check(fake.lastBody('POST /v1/coldread/reads/a1/answer')['about']).equals('diffusion');
  });

  testWidgets('Missing Piece inbox: respond "I can help"', (tester) async {
    var answered = false;
    fake
      ..routes['GET /v1/missingpiece/inbox'] = ((_) => [{'id': 'm1', 'title': 'Need a Bayesian',
        'skills': ['Stan'], 'why': 'You list Stan', 'my_status': answered ? 'helping' : 'pinged'}])
      ..routes['POST /v1/missingpiece/requests/m1/respond'] = ((_) { answered = true; return {'status': 'helping'}; });
    await tester.pumpWidget(host(fake.services(), const MissingPieceInboxScreen()));
    await tester.pumpAndSettle();
    expect(find.text('Need a Bayesian'), findsOneWidget);
    await tester.tap(find.text('I can help'));
    await tester.pumpAndSettle();
    check(fake.lastBody('POST /v1/missingpiece/requests/m1/respond')).deepEquals({'response': 'help', 'note': ''});
    expect(find.text('You answered: helping'), findsOneWidget);
  });

  test('GET /v1/features drives the tools list with release labels; an error shows nothing extra', () async {
    // The one feature client is LaunchFeatures (launch_features.dart); FeaturesClient has no features call.
    final f = fake.services().launchFeatures;
    await f.refresh(); // no route: 404
    check(f.enabled).deepEquals(coreFeatures);
    fake.on('GET /v1/features', {'modules': {'profile': 'core', 'vault': 'labs'}, 'staff': false});
    await f.refresh();
    check(f.channels).deepEquals({'profile': 'core', 'vault': 'labs'});
    check(f.isOn('vault')).isTrue();
    check(f.labelOf('vault')).equals('Labs');
    check(f.labelOf('profile')).isNull();
    check(releaseLabel('labs')).equals('Labs');
    check(releaseLabel('core')).isNull();
  });
}
