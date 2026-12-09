import 'package:checks/checks.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:material_ui/material_ui.dart';
import 'package:zulip/agora/features/features_hub.dart';
import 'package:zulip/agora/features/launch_features.dart';
import 'package:zulip/agora/services.dart';
import 'package:zulip/agora/shell.dart';

import 'fake_http.dart';

/// the founder's launch decision: non-core features are hidden until the server enables them.
void main() {
  test('parses the plausible response shapes', () {
    check(parseEnabledFeatures(['vault', 'feed'])).deepEquals({'vault', 'feed'});
    check(parseEnabledFeatures({'features': ['vault']})).deepEquals({'vault'});
    check(parseEnabledFeatures({'enabled': ['coldread']})).deepEquals({'coldread'});
    check(parseEnabledFeatures({'features': {'vault': true, 'escrow': false}})).deepEquals({'vault'});
    check(parseEnabledFeatures({'vault': true, 'bots': false})).deepEquals({'vault'});
    check(parseEnabledFeatures({'features': [{'name': 'vault', 'enabled': true},
      {'module': 'bots', 'enabled': false}, {'key': 'assists'}]})).deepEquals({'vault', 'assists'});
    // the real server shape (services/agora/core/release_routes.py): {modules: {name: channel}, staff}
    check(parseEnabledFeatures({'modules': {'profile': 'core', 'vault': 'labs', 'bots': 'beta'}, 'staff': false}))
      .deepEquals({'profile', 'vault', 'bots'});
    check(parseFeatureChannels({'modules': {'vault': 'labs', 'escrow': 'off'}})).deepEquals({'vault': 'labs'});
    check(parseEnabledFeatures({'detail': 'Not Found'})).isEmpty(); // a bare map's strings are never modules
    check(parseEnabledFeatures('nonsense')).isEmpty();
    check(parseEnabledFeatures(null)).isEmpty();
  });

  test('missing endpoint, server error or junk: core only', () async {
    for (final answer in <Object?>[null, http.Response('{"detail":"x"}', 500), 'junk']) {
      final fake = FakeBackend();
      if (answer != null) fake.on('GET /v1/features', answer);
      final f = fake.services().launchFeatures;
      await f.refresh();
      check(f.enabled).deepEquals(coreFeatures);
      check(f.anyOn(Feature.tools)).isFalse();
    }
  });

  test('core features cannot be switched off by the answer', () async {
    final fake = FakeBackend()..on('GET /v1/features', {'features': ['vault']});
    final f = fake.services().launchFeatures;
    await f.refresh();
    check(f.enabled).deepEquals({...coreFeatures, 'vault'});
    f.reset();
    check(f.enabled).deepEquals(coreFeatures);
  });

  test('real server answer: tools on with their channel, staff flag, reset forgets both', () async {
    final fake = FakeBackend()
      ..on('GET /v1/features', {'modules': {'profile': 'core', 'vault': 'labs', 'coldread': 'ga'}, 'staff': true});
    final f = fake.services().launchFeatures;
    await f.refresh();
    check(f.enabled).deepEquals({...coreFeatures, 'vault', 'coldread'});
    check(f.anyOn(Feature.tools)).isTrue();
    check(f.labelOf(Feature.vault)).equals('Labs');
    check(f.labelOf(Feature.coldRead)).isNull();
    check(f.labelOf(Feature.escrow)).isNull(); // off: no label
    check(f.staff).isTrue();
    f.reset();
    check(f.channels).isEmpty();
    check(f.staff).isFalse();
  });

  Future<AgoraServices> shellWith(WidgetTester tester, FakeBackend fake) async {
    fake
      ..on('GET /v1/feed/home', {'items': <Object>[], 'feed_linked': true})
      ..on('GET /v1/matching/collision', <String, Object?>{});
    final s = fake.services();
    await s.launchFeatures.refresh();
    await tester.pumpWidget(AgoraScope(services: s,
      child: const MaterialApp(home: AgoraShell(chats: Text('chats')))));
    await tester.pumpAndSettle();
    return s;
  }

  testWidgets('no features endpoint: Tools is hidden, core tabs stay', (tester) async {
    await shellWith(tester, FakeBackend());
    expect(find.byTooltip('Tools'), findsNothing);
    expect(find.byTooltip('Groups'), findsOneWidget);
    for (final t in ['Home', 'Discover', 'Chats', 'Notifications', 'Profile']) {
      expect(find.text(t), findsWidgets);
    }
  });

  testWidgets('an enabled tool shows Tools with only that tool', (tester) async {
    await shellWith(tester, FakeBackend()..on('GET /v1/features', {'features': ['vault']}));
    await tester.tap(find.byTooltip('Tools'));
    await tester.pumpAndSettle();
    expect(find.byType(FeaturesHub), findsOneWidget);
    expect(find.text('Idea Vault'), findsOneWidget);
    expect(find.text('Over My Shoulder'), findsNothing);
    expect(find.text('Cold Read'), findsNothing);
    expect(find.text('Workspaces and payments'), findsNothing);
  });

  testWidgets('real answer shape: Tools lists the tool with its release label', (tester) async {
    await shellWith(tester, FakeBackend()..on('GET /v1/features',
      {'modules': {'profile': 'core', 'vault': 'labs', 'coldread': 'ga'}, 'staff': false}));
    await tester.tap(find.byTooltip('Tools'));
    await tester.pumpAndSettle();
    expect(find.text('Idea Vault'), findsOneWidget);
    expect(find.text('Cold Read'), findsOneWidget);
    expect(find.widgetWithText(Chip, 'Labs'), findsOneWidget); // vault only; ga has no label
  });
}
