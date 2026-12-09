import 'json_http.dart';

/// A post from `GET /v1/feed/home` (feed/service.py `enrich`): the feed engine's status,
/// already filtered by Agora for this viewer (blocks, mutes, muted words, banned authors).
/// [text] is plain text (the server strips the engine's HTML).
class FeedStatus {
  const FeedStatus({required this.id, required this.accountId, required this.text,
    this.createdAt, this.replies = 0, this.reblogs = 0, this.favourites = 0, this.url,
    this.authorUserId, this.authorName, this.discussGroupId});

  factory FeedStatus.fromJson(Json j) {
    final author = j['author'] is Map ? obj(j['author']) : null;
    return FeedStatus(
      id: str(j['id']),
      accountId: str(j['account_id']),
      text: str(j['text']),
      createdAt: date(j['created_at']),
      replies: integer(j['replies']),
      reblogs: integer(j['reblogs']),
      favourites: integer(j['favourites']),
      url: strOrNull(j['url']),
      authorUserId: author == null ? null : strOrNull(author['user_id']),
      authorName: author == null ? null : strOrNull(author['display_name']),
      discussGroupId: strOrNull(j['discuss_group_id']));
  }

  /// The feed engine's status id (used for like, boost, reply and Discuss).
  final String id;

  /// The feed engine's account id of the author.
  final String accountId;
  final String text;
  final DateTime? createdAt;
  final int replies;
  final int reblogs;
  final int favourites;
  final String? url;

  /// The author's Agora user id, when the author is an Agora member.
  final String? authorUserId;
  final String? authorName;
  final String? discussGroupId;

  String get label => (authorName?.isNotEmpty ?? false) ? authorName! : 'Feed member';
}

/// `GET /v1/feed/home`: `feedLinked` is false (and [items] empty) until the member connects their feed.
class FeedTimeline {
  const FeedTimeline({required this.items, this.feedLinked = true});

  factory FeedTimeline.fromJson(Object? body) {
    if (body is List) return FeedTimeline(items: [for (final i in objList(body)) FeedStatus.fromJson(i)]);
    final j = obj(body);
    return FeedTimeline(items: [for (final i in objList(j['items'])) FeedStatus.fromJson(i)],
      feedLinked: j['feed_linked'] != false);
  }

  final List<FeedStatus> items;
  final bool feedLinked;
}
