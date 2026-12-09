import 'package:checks/checks.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:zulip/agora/screens/about.dart';
import 'package:zulip/agora/screens/groups.dart';
import 'package:zulip/agora/screens/policy.dart';
import 'package:zulip/agora/screens/requests.dart';
import 'package:zulip/agora/screens/settings.dart';
import 'package:zulip/agora/services.dart';

import 'fake_http.dart';

Widget host(AgoraServices s, Widget child) =>
  AgoraScope(services: s, child: MaterialApp(home: child));

void main() {
  testWidgets('accept shows the interview sheet; rating from Interviews tab', (tester) async {
    final fake = FakeBackend()
      ..on('GET /v1/requests/incoming', [<String, Object?>{
        'id': 'r1', 'from_user_id': 'u5', 'to_user_id': 'me', 'note': 'Hi', 'status': 'pending'}])
      ..on('GET /v1/requests/outgoing', <Object>[])
      ..on('GET /v1/profile/u5', {'user_id': 'u5', 'display_name': 'Dana'})
      ..on('POST /v1/requests/r1/accept', {'request': {'id': 'r1'},
        'interview': {'id': 'iv1', 'conversation_id': 'c1', 'jitsi_url': 'https://meet.test/x'}})
      ..on('POST /v1/requests/interviews/iv1/rate', {'ok': true});
    final s = fake.services();
    await tester.pumpWidget(host(s, const Scaffold(body: RequestsScreen())));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Accept'));
    await tester.pumpAndSettle();
    expect(find.text('Open the chat'), findsOneWidget);
    expect(find.text('Join the video call'), findsOneWidget);
    await tester.tap(find.text('Open the chat'));
    await tester.pumpAndSettle();
    check(s.push.lastTap.value!.tab.name).equals('chats');

    await tester.tap(find.text('Interviews'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Rate fit'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Good fit'));
    await tester.pump();
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    check(fake.lastBody('POST /v1/requests/interviews/iv1/rate')).deepEquals({'good_fit': true, 'note': ''});
    expect(find.text('Interviews you accept appear here.'), findsOneWidget);
  });

  testWidgets('group detail lists members, labels agents and bots; assistant answer is labelled', (tester) async {
    final fake = FakeBackend()
      ..on('GET /v1/groups/g1', {'id': 'g1', 'name': 'Bayes club', 'ai_policy': 'post',
        'member_count': 2, 'my_role': 'admin'})
      ..on('GET /v1/groups/g1/members', [
        {'user_id': 'u1', 'display_name': 'Ana', 'role': 'admin'},
        {'user_id': 'a1', 'display_name': 'Scribe', 'role': 'member', 'is_agent': true}])
      ..on('GET /v1/bots/groups/g1', [{'id': 'b', 'name': 'Poll', 'label': 'Third-party bot (not run by Agora)'}])
      ..on('POST /v1/agents/groups/g1/ask', {'answer': 'You agreed on priors.', 'label': 'AI assistant'})
      ..on('GET /v1/features', {'features': ['agents', 'bots']});
    final services = fake.services();
    await services.launchFeatures.refresh();
    await tester.pumpWidget(host(services, const GroupDetailScreen(groupId: 'g1')));
    await tester.pumpAndSettle();
    expect(find.text('Scribe'), findsOneWidget);
    expect(find.text('AI agent'), findsOneWidget);
    expect(find.textContaining('Third-party bot'), findsOneWidget);
    await tester.tap(find.text('Group assistant'));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Summarise'));
    await tester.pumpAndSettle();
    expect(find.text('AI assistant'), findsOneWidget);
    expect(find.text('You agreed on priors.'), findsOneWidget);
  });

  testWidgets('group detail hides non-core tools when the server enables none', (tester) async {
    final fake = FakeBackend()
      ..on('GET /v1/groups/g1', {'id': 'g1', 'name': 'Bayes club', 'ai_policy': 'post', 'my_role': 'admin'})
      ..on('GET /v1/groups/g1/members', [{'user_id': 'u1', 'display_name': 'Ana', 'role': 'admin'}])
      ..on('GET /v1/bots/groups/g1', [{'id': 'b', 'name': 'Poll', 'label': 'Third-party bot'}]);
    await tester.pumpWidget(host(fake.services(), const GroupDetailScreen(groupId: 'g1')));
    await tester.pumpAndSettle();
    expect(find.text('Ana'), findsOneWidget);
    expect(find.text('AI policy'), findsOneWidget);
    expect(find.text('Group assistant'), findsNothing);
    expect(find.text('Second Opinion'), findsNothing);
    expect(find.textContaining('Bots'), findsNothing);
    check(fake.requests.where((r) => r.url.path == '/v1/bots/groups/g1')).isEmpty();
  });

  testWidgets('settings: AI opt-in toggles and visibility changes are sent', (tester) async {
    final fake = FakeBackend()
      ..on('GET /v1/agents/settings', {'ai_opt_in': false})
      ..on('PUT /v1/agents/settings', {'ai_opt_in': true})
      ..on('GET /v1/profile/me', {'user_id': 'me', 'visibility': {'bio': 'public'}})
      ..on('PATCH /v1/profile/me', {'user_id': 'me'});
    await tester.pumpWidget(host(fake.services(), const AiSettingsScreen()));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('ai-opt-in')));
    await tester.pumpAndSettle();
    check(fake.lastBody('PUT /v1/agents/settings')).deepEquals({'ai_opt_in': true});

    await tester.pumpWidget(host(fake.services(), const VisibilityScreen()));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('vis-bio')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('matches').last);
    await tester.pumpAndSettle();
    check(fake.lastBody('PATCH /v1/profile/me')).deepEquals({'visibility': {'bio': 'matches'}});
  });

  testWidgets('delete account asks for confirmation then calls DELETE /account/me', (tester) async {
    final fake = FakeBackend()..on('DELETE /v1/account/me', {'status': 'deleted'});
    await tester.pumpWidget(host(fake.services(), const SettingsScreen()));
    await tester.tap(find.text('Delete my account'));
    await tester.pumpAndSettle();
    check(fake.requests).isEmpty();
    await tester.tap(find.byKey(const Key('confirm-delete')));
    await tester.pumpAndSettle();
    check(fake.requests.map((r) => '${r.method} ${r.url.path}')).contains('DELETE /v1/account/me');
  });

  testWidgets('policy page shows server rules and the safety contact; falls back offline', (tester) async {
    final fake = FakeBackend()
      ..on('GET /v1/moderation/policy', {'minimum_age': 18, 'summary': ['Be respectful.'],
        'contact_email': 'safety@agora.example'});
    await tester.pumpWidget(host(fake.services(), const ModerationPolicyScreen()));
    await tester.pumpAndSettle();
    expect(find.text('Be respectful.'), findsOneWidget);
    expect(find.text('safety@agora.example'), findsOneWidget);

    await tester.pumpWidget(host(FakeBackend().services(), const ModerationPolicyScreen(key: Key('x'))));
    await tester.pumpAndSettle();
    expect(find.textContaining('block anyone'), findsOneWidget);
  });

  testWidgets('About shows the Apache 2.0 Zulip attribution', (tester) async {
    await tester.pumpWidget(const MaterialApp(home: AboutAgoraScreen()));
    expect(find.textContaining('Apache License, Version 2.0'), findsOneWidget);
    expect(find.textContaining('zulip-flutter'), findsOneWidget);
  });
}
