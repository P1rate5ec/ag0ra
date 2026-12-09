import 'package:checks/checks.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:zulip/agora/screens/home_feed.dart';
import 'package:zulip/agora/services.dart';

import 'fake_http.dart';

/// Audit N18 (third pass): the phone's Home feed must go through Agora's API, which applies
/// blocks, mutes and muted words for the viewer, never straight to the feed engine.
Widget _home(AgoraServices s) =>
  AgoraScope(services: s, child: const MaterialApp(home: Scaffold(body: HomeFeedScreen())));

Map<String, Object?> _item(String id, String text, {String? userId, String name = 'Bob'}) => {
  'id': id, 'account_id': 'acc-$id', 'text': text, 'replies': 1, 'reblogs': 2, 'favourites': 3,
  'author': userId == null ? null : {'user_id': userId, 'display_name': name},
};

void main() {
  late FakeBackend fake;

  setUp(() {
    fake = FakeBackend()
      // The engine would return a post the viewer muted; Agora's API already dropped it.
      ..on('GET /api/v1/timelines/home', [statusJson('muted', content: '<p>muted word</p>')])
      ..on('GET /v1/feed/home', {'feed_linked': true, 'items': [
        _item('s1', 'A paper on priors', userId: 'u2'),
        _item('s2', 'From outside Agora'),
      ]});
  });

  testWidgets('reads only GET /v1/feed/home, never the engine timeline', (tester) async {
    await tester.pumpWidget(_home(fake.services()));
    await tester.pumpAndSettle();
    expect(find.text('A paper on priors'), findsOneWidget);
    expect(find.text('From outside Agora'), findsOneWidget);
    expect(find.text('muted word'), findsNothing);
    check(fake.requests.map((r) => r.url.path)).not((it) => it.contains('/api/v1/timelines/home'));
    check(fake.last('GET /v1/feed/home').url.queryParameters['limit']).equals('40');
  });

  testWidgets('not connected: offers Connect feed through Agora', (tester) async {
    fake
      ..on('GET /v1/feed/home', {'feed_linked': false, 'items': <Object>[]})
      ..on('POST /v1/account/feed/link', {'authorize_url': 'https://social.test/oauth/authorize?x=1'});
    await tester.pumpWidget(_home(fake.services()));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Connect feed'));
    await tester.pumpAndSettle();
    check(fake.requests.map((r) => '${r.method} ${r.url.path}')).contains('POST /v1/account/feed/link');
  });

  testWidgets('a new post goes through Agora (text check), not the engine', (tester) async {
    fake.on('POST /v1/feed/posts', {'status_id': 's9'});
    await tester.pumpWidget(_home(fake.services()));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('New post'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), 'Hello all');
    await tester.tap(find.text('Post'));
    await tester.pumpAndSettle();
    check(fake.lastBody('POST /v1/feed/posts')).deepEquals({'text': 'Hello all', 'visibility': 'public'});
    check(fake.requests.where((r) => r.url.path == '/api/v1/statuses')).isEmpty();
  });

  testWidgets('blocking an Agora member uses Agora blocks, then reloads', (tester) async {
    fake.on('POST /v1/moderation/blocks/u2', {'blocked': true});
    await tester.pumpWidget(_home(fake.services()));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('More').first);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Block Bob'));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(FilledButton, 'Block'));
    await tester.pumpAndSettle();
    check(fake.requests.map((r) => '${r.method} ${r.url.path}')).contains('POST /v1/moderation/blocks/u2');
    check(fake.requests.where((r) => r.url.path.contains('/api/v1/accounts/'))).isEmpty();
    check(fake.requests.where((r) => r.url.path == '/v1/feed/home').length).equals(2);
  });
}
