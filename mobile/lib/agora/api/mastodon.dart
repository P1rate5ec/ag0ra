/// Mastodon REST client, written from the public API docs
/// (docs.joinmastodon.org/methods/...). Not derived from Mastodon's GPL apps.
library;

import 'json_http.dart';

class MastodonAccount {
  const MastodonAccount({required this.id, required this.username,
    required this.acct, this.displayName = '', this.avatar = '', this.note = ''});

  factory MastodonAccount.fromJson(Json j) => MastodonAccount(
    id: str(j['id']),
    username: str(j['username']),
    acct: str(j['acct']),
    displayName: str(j['display_name']),
    avatar: str(j['avatar']),
    note: str(j['note']));

  final String id;
  final String username;
  final String acct;
  final String displayName;
  final String avatar;

  /// HTML bio.
  final String note;

  String get label => displayName.isNotEmpty ? displayName : username;
}

/// A post. `content` is HTML from the server; render it as text only.
class MastodonStatus {
  const MastodonStatus({required this.id, required this.account,
    required this.content, this.createdAt, this.inReplyToId,
    this.favourited = false, this.reblogged = false, this.favouritesCount = 0,
    this.reblogsCount = 0, this.repliesCount = 0, this.reblog, this.url,
    this.spoilerText = '', this.visibility = 'public'});

  factory MastodonStatus.fromJson(Json j) => MastodonStatus(
    id: str(j['id']),
    account: MastodonAccount.fromJson(obj(j['account'])),
    content: str(j['content']),
    createdAt: date(j['created_at']),
    inReplyToId: strOrNull(j['in_reply_to_id']),
    favourited: boolean(j['favourited']),
    reblogged: boolean(j['reblogged']),
    favouritesCount: integer(j['favourites_count']),
    reblogsCount: integer(j['reblogs_count']),
    repliesCount: integer(j['replies_count']),
    reblog: j['reblog'] is Map ? MastodonStatus.fromJson(obj(j['reblog'])) : null,
    url: strOrNull(j['url']),
    spoilerText: str(j['spoiler_text']),
    visibility: str(j['visibility'], 'public'),
  );

  final String id;
  final MastodonAccount account;
  final String content;
  final DateTime? createdAt;
  final String? inReplyToId;
  final bool favourited;
  final bool reblogged;
  final int favouritesCount;
  final int reblogsCount;
  final int repliesCount;

  /// Set when this status is a boost of another.
  final MastodonStatus? reblog;
  final String? url;
  final String spoilerText;
  final String visibility;

  /// Plain text of [content] (tags stripped, entities decoded). Never render
  /// server HTML directly.
  String get plainText => htmlToPlainText(content);
}

class MastodonNotification {
  const MastodonNotification({required this.id, required this.type,
    required this.account, this.status, this.createdAt});

  factory MastodonNotification.fromJson(Json j) => MastodonNotification(
    id: str(j['id']),
    type: str(j['type']),
    account: MastodonAccount.fromJson(obj(j['account'])),
    status: j['status'] is Map ? MastodonStatus.fromJson(obj(j['status'])) : null,
    createdAt: date(j['created_at']));

  final String id;

  /// mention, status, reblog, follow, follow_request, favourite, poll, update...
  final String type;
  final MastodonAccount account;
  final MastodonStatus? status;
  final DateTime? createdAt;
}

class MastodonRelationship {
  const MastodonRelationship({required this.id, this.following = false,
    this.requested = false});

  factory MastodonRelationship.fromJson(Json j) => MastodonRelationship(
    id: str(j['id']), following: boolean(j['following']),
    requested: boolean(j['requested']));

  final String id;
  final bool following;
  final bool requested;
}

/// Mastodon API v1 client.
///
/// TODO(reconcile): the spec wants one Keycloak token for every backend.
/// Mastodon accepts its own OAuth tokens; with Keycloak as its OIDC provider
/// the app still needs a Mastodon-issued token (or a token-exchange step in
/// our account service). The token provider is injectable for that reason.
class MastodonClient {
  MastodonClient(this.http);

  final JsonHttp http;

  /// `GET /api/v1/timelines/home`
  Future<List<MastodonStatus>> homeTimeline({String? maxId, int limit = 20}) async =>
    _statuses(await http.get('/api/v1/timelines/home',
      query: {'max_id': maxId, 'limit': limit}));

  /// `POST /api/v1/statuses`
  Future<MastodonStatus> post(String text, {String? inReplyToId,
      String visibility = 'public', String? spoilerText}) async =>
    MastodonStatus.fromJson(obj(await http.post('/api/v1/statuses', body: {
      'status': text,
      'visibility': visibility,
      'in_reply_to_id': ?inReplyToId,
      if (spoilerText != null && spoilerText.isNotEmpty) 'spoiler_text': spoilerText,
    })));

  /// Reply: a status with `in_reply_to_id`. Mastodon expects the mention of the
  /// author in the text; we prefix it if missing.
  Future<MastodonStatus> reply(MastodonStatus to, String text) {
    final mention = '@${to.account.acct}';
    final body = text.contains(mention) ? text : '$mention $text';
    return post(body, inReplyToId: to.id, visibility: to.visibility == 'direct' ? 'direct' : 'public');
  }

  Future<MastodonStatus> favourite(String id) async =>
    MastodonStatus.fromJson(obj(await http.post('/api/v1/statuses/$id/favourite')));

  Future<MastodonStatus> unfavourite(String id) async =>
    MastodonStatus.fromJson(obj(await http.post('/api/v1/statuses/$id/unfavourite')));

  /// Boost (reblog).
  Future<MastodonStatus> boost(String id) async =>
    MastodonStatus.fromJson(obj(await http.post('/api/v1/statuses/$id/reblog')));

  Future<MastodonStatus> unboost(String id) async =>
    MastodonStatus.fromJson(obj(await http.post('/api/v1/statuses/$id/unreblog')));

  Future<MastodonRelationship> follow(String accountId) async =>
    MastodonRelationship.fromJson(obj(await http.post('/api/v1/accounts/$accountId/follow')));

  Future<MastodonRelationship> unfollow(String accountId) async =>
    MastodonRelationship.fromJson(obj(await http.post('/api/v1/accounts/$accountId/unfollow')));

  /// `POST /api/v1/accounts/:id/block` (docs.joinmastodon.org/methods/accounts/#block).
  Future<MastodonRelationship> block(String accountId) async =>
    MastodonRelationship.fromJson(obj(await http.post('/api/v1/accounts/$accountId/block')));

  Future<List<MastodonStatus>> accountStatuses(String accountId, {int limit = 20}) async =>
    _statuses(await http.get('/api/v1/accounts/$accountId/statuses', query: {'limit': limit}));

  /// `GET /api/v1/notifications`
  Future<List<MastodonNotification>> notifications({String? maxId, int limit = 30}) async =>
    [for (final n in objList(await http.get('/api/v1/notifications',
      query: {'max_id': maxId, 'limit': limit}))) MastodonNotification.fromJson(n)];

  static List<MastodonStatus> _statuses(Object? v) =>
    [for (final s in objList(v)) MastodonStatus.fromJson(s)];
}

final _tag = RegExp(r'<[^>]*>');
final _br = RegExp(r'<br\s*/?>|</p>\s*<p>', caseSensitive: false);

/// Very small HTML-to-text for Mastodon status content.
String htmlToPlainText(String html) {
  final withBreaks = html.replaceAll(_br, '\n');
  return withBreaks
    .replaceAll(_tag, '')
    .replaceAll('&lt;', '<')
    .replaceAll('&gt;', '>')
    .replaceAll('&quot;', '"')
    .replaceAll('&#39;', "'")
    .replaceAll('&nbsp;', ' ')
    .replaceAll('&amp;', '&')
    .trim();
}
