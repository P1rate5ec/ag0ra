import 'api/agora_models.dart';
import 'api/mastodon.dart';

/// One row in the merged Notifications tab.
class MergedNotification {
  const MergedNotification({required this.id, required this.source,
    required this.title, this.body = '', this.createdAt, this.read = false,
    this.agoraId});

  final String id;

  /// agora / chat / feed (see [notificationSource]).
  final String source;
  final String title;
  final String body;
  final DateTime? createdAt;
  final bool read;

  /// Set for rows that came from our API (so they can be marked read).
  final String? agoraId;
}

/// The API writes `source` as agora | chat | feed (services/agora/core/notify.py). Older
/// builds and the client-side merge used the engine names; both map to the same three values.
String notificationSource(String source) => switch (source) {
  'feed' || 'mastodon' => 'feed',
  'chat' || 'zulip' => 'chat',
  _ => 'agora',
};

String mastodonTitle(MastodonNotification n) {
  final who = n.account.label;
  return switch (n.type) {
    'mention' => '$who mentioned you',
    'favourite' => '$who liked your post',
    'reblog' => '$who boosted your post',
    'follow' => '$who followed you',
    'follow_request' => '$who asked to follow you',
    'status' => '$who posted',
    _ => '$who: ${n.type}',
  };
}

/// Merges our API's notifications with Mastodon's.
///
/// The spec says notifications are "merged by our API". If the server already
/// returns feed rows (`source == "feed"`) we trust it and ignore the
/// client-side Mastodon list; otherwise we merge here. Newest first.
List<MergedNotification> mergeNotifications(
    List<AgoraNotification> agora, List<MastodonNotification> mastodon) {
  final serverMerged = agora.any((n) => notificationSource(n.source) == 'feed');
  final out = <MergedNotification>[
    for (final n in agora)
      MergedNotification(id: 'agora:${n.id}', agoraId: n.id, source: notificationSource(n.source),
        title: n.title.isNotEmpty ? n.title : n.kind, body: n.body,
        createdAt: n.createdAt, read: n.read),
    if (!serverMerged)
      for (final n in mastodon)
        MergedNotification(id: 'mastodon:${n.id}', source: 'feed',
          title: mastodonTitle(n), body: n.status?.plainText ?? '',
          createdAt: n.createdAt, read: true),
  ];
  final epoch = DateTime.fromMillisecondsSinceEpoch(0);
  out.sort((a, b) => (b.createdAt ?? epoch).compareTo(a.createdAt ?? epoch));
  return out;
}
