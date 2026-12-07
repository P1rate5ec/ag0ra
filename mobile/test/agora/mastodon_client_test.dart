import 'package:checks/checks.dart';
import 'package:test/scaffolding.dart';
import 'package:zulip/agora/api/agora_models.dart';
import 'package:zulip/agora/api/mastodon.dart';
import 'package:zulip/agora/notifications_merge.dart';

import 'fake_http.dart';

void main() {
  late FakeBackend fake;
  late MastodonClient masto;

  setUp(() {
    fake = FakeBackend();
    masto = fake.services().mastodon;
  });

  test('home timeline parses statuses and boosts', () async {
    fake.on('GET /api/v1/timelines/home', [
      statusJson('1', content: '<p>Hi &amp; welcome<br>line two</p>'),
      {...statusJson('2'), 'reblog': statusJson('3', content: '<p>original</p>')},
    ]);
    final items = await masto.homeTimeline(limit: 10);
    check(items).length.equals(2);
    check(items[0].plainText).equals('Hi & welcome\nline two');
    check(items[1].reblog!.plainText).equals('original');
    check(fake.last('GET /api/v1/timelines/home').url.queryParameters)
      .deepEquals({'limit': '10'});
  });

  test('post and reply', () async {
    fake.on('POST /api/v1/statuses', statusJson('9'));
    await masto.post('hello');
    check(fake.lastBody('POST /api/v1/statuses'))
      .deepEquals({'status': 'hello', 'visibility': 'public'});
    final parent = MastodonStatus.fromJson(statusJson('5'));
    await masto.reply(parent, 'agreed');
    check(fake.lastBody('POST /api/v1/statuses')).deepEquals(
      {'status': '@bob agreed', 'visibility': 'public', 'in_reply_to_id': '5'});
  });

  test('favourite, boost, follow use documented paths', () async {
    fake.on('POST /api/v1/statuses/5/favourite', statusJson('5', favourited: true));
    fake.on('POST /api/v1/statuses/5/reblog', statusJson('5', reblogged: true));
    fake.on('POST /api/v1/accounts/a1/follow', {'id': 'a1', 'following': true});
    check((await masto.favourite('5')).favourited).isTrue();
    check((await masto.boost('5')).reblogged).isTrue();
    check((await masto.follow('a1')).following).isTrue();
  });

  test('notifications and client-side merge', () async {
    fake.on('GET /api/v1/notifications', [{
      'id': 'm1', 'type': 'favourite', 'created_at': '2026-12-05T11:00:00Z',
      'account': {'id': 'a1', 'username': 'bob', 'acct': 'bob', 'display_name': 'Bob'},
      'status': statusJson('5'),
    }]);
    final m = await masto.notifications();
    final merged = mergeNotifications([
      AgoraNotification(id: 'n1', kind: 'request.received', title: 'New request',
        createdAt: DateTime.utc(2026, 12, 5, 9)),
    ], m);
    check(merged.map((n) => n.title)).deepEquals(['Bob liked your post', 'New request']);
    check(merged.first.source).equals('feed');
    check(merged.last.agoraId).equals('n1');
  });

  test('merge trusts server when it already merged Mastodon', () {
    final masto = [MastodonNotification.fromJson({'id': 'm1', 'type': 'follow',
      'account': {'id': 'a1', 'username': 'bob', 'acct': 'bob'}})];
    final merged = mergeNotifications([
      const AgoraNotification(id: 'n1', kind: 'feed.follow', title: 'Bob followed you', source: 'mastodon'),
    ], masto);
    check(merged).length.equals(1);
  });

  test('server sources agora|chat|feed drive icons and routing (review 736d350 #18)', () {
    check(notificationSource('feed')).equals('feed');
    check(notificationSource('chat')).equals('chat');
    check(notificationSource('zulip')).equals('chat');
    check(notificationSource('agora')).equals('agora');
    final masto = [MastodonNotification.fromJson({'id': 'm1', 'type': 'follow',
      'account': {'id': 'a1', 'username': 'bob', 'acct': 'bob'}})];
    final merged = mergeNotifications([
      const AgoraNotification(id: 'n1', kind: 'feed.follow', title: 'Bob followed you', source: 'feed'),
      const AgoraNotification(id: 'n2', kind: 'chat.mention', title: 'Lin mentioned you', source: 'chat'),
    ], masto);
    check(merged).length.equals(2);  // the server already merged the feed: no client-side duplicate
    check(merged.map((n) => n.source).toSet()).deepEquals({'feed', 'chat'});
  });
}
