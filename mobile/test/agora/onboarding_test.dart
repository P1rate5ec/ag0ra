import 'package:checks/checks.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:zulip/agora/app.dart';
import 'package:zulip/agora/screens/onboarding.dart';
import 'package:zulip/agora/services.dart';

import 'fake_http.dart';

Widget host(AgoraServices s, Widget child) =>
  AgoraScope(services: s, child: MaterialApp(home: child));

void main() {
  testWidgets('onboarding asks for a date of birth once, then saves steps', (tester) async {
    final fake = FakeBackend()
      ..on('POST /v1/account/confirm-age', {'age_checked': true, 'adult_confirmed': true})
      ..on('PUT /v1/profile/onboarding', {'steps': <Object>[], 'completed': false});
    var done = false;
    await tester.pumpWidget(host(fake.services(), OnboardingFlow(onDone: () => done = true)));
    final next = find.byKey(const Key('onboarding-next'));
    check(tester.widget<FilledButton>(next).onPressed).isNull();
    expect(find.textContaining('18'), findsNothing);
    await tester.tap(find.byKey(const Key('birth-date')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('OK'));  // the picker opens on a valid default date
    await tester.pumpAndSettle();
    await tester.tap(next);
    await tester.pumpAndSettle();
    check(fake.lastBody('POST /v1/account/confirm-age').keys.toList()).deepEquals(['birth_date']);
    expect(find.text('About you'), findsOneWidget);

    await tester.enterText(find.widgetWithText(TextField, 'Display name'), 'Alice');
    await tester.tap(next);
    await tester.pumpAndSettle();
    check(fake.lastBody('PUT /v1/profile/onboarding'))
      .deepEquals({'step': 'basics', 'data': {'display_name': 'Alice', 'bio': ''}, 'skip': false});

    for (var i = 0; i < 3; i++) {
      await tester.tap(find.text('Skip for now'));
      await tester.pumpAndSettle();
    }
    check(fake.lastBody('PUT /v1/profile/onboarding'))
      .deepEquals({'step': 'open', 'data': <String, Object?>{}, 'skip': true});
    check(done).isTrue();
  });

  testWidgets('gate shows shell when onboarding is complete', (tester) async {
    final fake = FakeBackend()
      ..on('GET /v1/account/me', {'user_id': 'u1', 'adult_confirmed': true})
      ..on('GET /v1/profile/onboarding', {'steps': <Object>[], 'completed': true})
      ..on('GET /v1/feed/home', {'items': <Object>[], 'feed_linked': true});
    await tester.pumpWidget(AgoraApp(services: fake.services(), chats: const Text('CHATS')));
    await tester.pumpAndSettle();
    expect(find.text('Discover'), findsOneWidget);
    expect(find.text('Date of birth'), findsNothing);
  });

  // Age gate (the founder 2026-12-06): sign-up from 13 with a one-time date-of-birth check; the app
  // never asks "are you 18" and never shows an age. 18+ only matters for money features.
  testWidgets('gate shows the date-of-birth step for accounts without an age check', (tester) async {
    final fake = FakeBackend()
      ..on('GET /v1/account/me', {'user_id': 'u1', 'age_checked': false, 'adult_confirmed': false})
      ..on('GET /v1/profile/onboarding', {'steps': <Object>[], 'completed': false});
    await tester.pumpWidget(AgoraApp(services: fake.services(), chats: const Text('CHATS')));
    await tester.pumpAndSettle();
    expect(find.text('Welcome'), findsOneWidget);
    expect(find.text('Date of birth'), findsOneWidget);
    expect(find.textContaining('18'), findsNothing);
  });

  testWidgets('gate lets a checked 13-17 member (not adult) into the shell', (tester) async {
    final fake = FakeBackend()
      ..on('GET /v1/account/me', {'user_id': 'u1', 'age_checked': true, 'adult_confirmed': false})
      ..on('GET /v1/profile/onboarding', {'steps': <Object>[], 'completed': true})
      ..on('GET /v1/feed/home', {'items': <Object>[], 'feed_linked': true});
    await tester.pumpWidget(AgoraApp(services: fake.services(), chats: const Text('CHATS')));
    await tester.pumpAndSettle();
    expect(find.text('Discover'), findsOneWidget);
    expect(find.text('Date of birth'), findsNothing);
  });

  testWidgets('age-checked member with unfinished profile skips the date step', (tester) async {
    final fake = FakeBackend()
      ..on('GET /v1/account/me', {'user_id': 'u1', 'age_checked': true, 'adult_confirmed': false})
      ..on('GET /v1/profile/onboarding', {'steps': <Object>[], 'completed': false});
    await tester.pumpWidget(AgoraApp(services: fake.services(), chats: const Text('CHATS')));
    await tester.pumpAndSettle();
    expect(find.text('About you'), findsOneWidget);
    expect(find.text('Date of birth'), findsNothing);
  });
}
