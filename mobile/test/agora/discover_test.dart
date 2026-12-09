import 'package:checks/checks.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:zulip/agora/screens/discover.dart';
import 'package:zulip/agora/services.dart';
import 'package:zulip/agora/shell.dart';

import 'fake_http.dart';

Map<String, Object?> card(String id, String name) => {
  'user_id': id, 'display_name': name, 'score': 0.7,
  'why': 'You both study $name things', 'fields': ['physics'],
  'cross_field': id == 'u2', 'shared_methods': ['MCMC'], 'shared_topics': ['dark matter'],
};

Widget host(AgoraServices s, Widget child) =>
  AgoraScope(services: s, child: MaterialApp(home: Scaffold(body: child)));

void main() {
  late FakeBackend fake;

  setUp(() {
    fake = FakeBackend();
    fake.on('GET /v1/matching/suggestions', {'items': [card('u2', 'Bea'), card('u3', 'Cal')]});
    fake.on('POST /v1/matching/suggestions/u2/save', {'ok': true});
    fake.on('POST /v1/matching/suggestions/u2/skip', {'ok': true});
    fake.on('POST /v1/requests', {'id': 'r1', 'from_user_id': 'me', 'to_user_id': 'u2', 'status': 'pending'});
  });

  testWidgets('shows first card with why-you-match line', (tester) async {
    await tester.pumpWidget(host(fake.services(), const DiscoverScreen()));
    await tester.pumpAndSettle();
    expect(find.text('Bea'), findsOneWidget);
    expect(find.text('You both study Bea things'), findsOneWidget);
    expect(find.text('Cross-field match'), findsOneWidget);
    expect(find.text('MCMC'), findsOneWidget);
    expect(find.text('Cal'), findsNothing);
  });

  testWidgets('skip button calls skip and shows next card', (tester) async {
    await tester.pumpWidget(host(fake.services(), const DiscoverScreen()));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('discover-skip')));
    await tester.pumpAndSettle();
    check(fake.requests.map((r) => r.url.path)).contains('/v1/matching/suggestions/u2/skip');
    expect(find.text('Cal'), findsOneWidget);
  });

  testWidgets('swipe right saves', (tester) async {
    await tester.pumpWidget(host(fake.services(), const DiscoverScreen()));
    await tester.pumpAndSettle();
    await tester.fling(find.byType(MatchCard), const Offset(500, 0), 1000);
    await tester.pumpAndSettle();
    check(fake.requests.map((r) => r.url.path)).contains('/v1/matching/suggestions/u2/save');
    expect(find.text('Cal'), findsOneWidget);
  });

  testWidgets('connect sends a request with the note', (tester) async {
    await tester.pumpWidget(host(fake.services(), const DiscoverScreen()));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('discover-connect')));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const Key('connect-note')), 'Love your MCMC work');
    await tester.tap(find.byKey(const Key('connect-send')));
    await tester.pumpAndSettle();
    check(fake.lastBody('POST /v1/requests'))
      .deepEquals({'to_user_id': 'u2', 'note': 'Love your MCMC work'});
    expect(find.text('Cal'), findsOneWidget);
  });

  testWidgets('failed action puts the card back', (tester) async {
    fake.routes.remove('POST /v1/matching/suggestions/u2/save');
    await tester.pumpWidget(host(fake.services(), const DiscoverScreen()));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('discover-save')));
    await tester.pumpAndSettle();
    expect(find.text('Bea'), findsOneWidget);
  });

  testWidgets('empty state', (tester) async {
    fake.on('GET /v1/matching/suggestions', {'items': <Object>[]});
    await tester.pumpWidget(host(fake.services(), const DiscoverScreen()));
    await tester.pumpAndSettle();
    expect(find.textContaining('No more suggestions'), findsOneWidget);
  });

  testWidgets('shell hosts chats placeholder in Chats tab', (tester) async {
    fake.on('GET /v1/feed/home', {'items': <Object>[], 'feed_linked': true});
    await tester.pumpWidget(host(fake.services(),
      const AgoraShell(chats: Text('ZULIP CHATS'))));
    await tester.pumpAndSettle();
    expect(find.textContaining('Your feed is empty'), findsOneWidget);
    await tester.tap(find.text('Chats'));
    await tester.pumpAndSettle();
    expect(find.text('ZULIP CHATS'), findsOneWidget);
  });
}
