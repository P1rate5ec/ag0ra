import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../api/feed_models.dart';
import '../api/mastodon.dart';
import '../services.dart';
import '../widgets/loader.dart';
import '../widgets/safety_menu.dart';

/// Home feed, read only through Agora's API (`GET /v1/feed/home`, the same as the web), so
/// the member's blocks, mutes and muted words apply on the phone too (audit N18). New posts
/// go through `POST /v1/feed/posts` (Agora's text check). Like, boost and reply act on the
/// feed engine directly with the member's own feed token, as before.
class HomeFeedScreen extends StatefulWidget {
  const HomeFeedScreen({super.key});

  @override
  State<HomeFeedScreen> createState() => _HomeFeedScreenState();
}

class _HomeFeedScreenState extends State<HomeFeedScreen> {
  Key _loaderKey = UniqueKey();

  void _reload() => setState(() => _loaderKey = UniqueKey());

  Future<void> _compose({FeedStatus? replyTo}) async {
    final posted = await showModalBottomSheet<bool>(context: context, isScrollControlled: true,
      builder: (_) => AgoraScope(services: AgoraScope.of(context),
        child: ComposeSheet(replyTo: replyTo)));
    if (posted == true) _reload();
  }

  Future<void> _connect() async {
    final api = AgoraScope.of(context).agora;
    try {
      final url = await api.startFeedLink();
      final ok = await launchUrl(url, mode: LaunchMode.externalApplication);
      if (!ok && mounted) showAgoraSnack(context, 'Could not open $url');
    } catch (e) {
      if (mounted) showAgoraSnack(context, 'Could not connect the feed: $e');
    }
  }

  Widget _notLinked() => Center(child: Padding(padding: const EdgeInsets.all(24), child: Column(
    mainAxisSize: MainAxisSize.min, children: [
      const Text('Connect your feed to see posts from people you follow.', textAlign: TextAlign.center),
      const SizedBox(height: 12),
      FilledButton(onPressed: _connect, child: const Text('Connect feed')),
      TextButton(onPressed: _reload, child: const Text('I have connected it')),
    ])));

  @override
  Widget build(BuildContext context) {
    final api = AgoraScope.of(context).agora;
    return AgoraLoader<FeedTimeline>(
      key: _loaderKey,
      load: () => api.homeFeed(),
      builder: (context, timeline, reload) {
        if (!timeline.feedLinked) return _notLinked();
        final items = timeline.items;
        return Scaffold(
          floatingActionButton: FloatingActionButton(
            tooltip: 'New post', onPressed: _compose, child: const Icon(Icons.edit)),
          body: items.isEmpty
            ? emptyList('Your feed is empty. Follow people you match with to fill it.')
            : ListView.separated(
                itemCount: items.length,
                separatorBuilder: (_, _) => const Divider(height: 1),
                itemBuilder: (context, i) => StatusTile(
                  key: ValueKey(items[i].id), status: items[i],
                  onReply: (s) => _compose(replyTo: s), onBlocked: _reload)));
      });
  }
}

/// The member's own feed token, for actions on the feed engine (like, boost, reply).
/// Keycloak mode asks them to connect it the first time; dev mode shares the Agora token.
Future<bool> ensureFeedToken(BuildContext context) async {
  final mt = AgoraScope.of(context).mastodonTokens;
  if (mt == null) return true;
  if (await mt.accessToken() != null || await mt.restore()) return true;
  try {
    await mt.signIn();
    return true;
  } catch (e) {
    if (context.mounted) showAgoraSnack(context, 'Could not connect the feed: $e');
    return false;
  }
}

class StatusTile extends StatefulWidget {
  const StatusTile({super.key, required this.status, required this.onReply, this.onBlocked});

  final FeedStatus status;
  final void Function(FeedStatus) onReply;
  final VoidCallback? onBlocked;

  @override
  State<StatusTile> createState() => _StatusTileState();
}

class _StatusTileState extends State<StatusTile> {
  late int _favourites = widget.status.favourites;
  late int _reblogs = widget.status.reblogs;
  bool _favourited = false;
  bool _reblogged = false;

  Future<void> _act(Future<MastodonStatus> Function() call) async {
    if (!await ensureFeedToken(context)) return;
    try {
      final s = await call();
      if (mounted) {
        setState(() {
          _favourited = s.favourited;
          _reblogged = s.reblogged;
          _favourites = s.favouritesCount;
          _reblogs = s.reblogsCount;
        });
      }
    } catch (e) {
      if (mounted) showAgoraSnack(context, 'Failed: $e');
    }
  }

  @override
  Widget build(BuildContext context) {
    final api = AgoraScope.of(context);
    final masto = api.mastodon;
    final s = widget.status;
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(s.label, style: Theme.of(context).textTheme.titleSmall),
        const SizedBox(height: 4),
        Text(s.text),
        Row(children: [
          IconButton(tooltip: 'Reply', icon: const Icon(Icons.reply), onPressed: () => widget.onReply(s)),
          Text('${s.replies}'),
          IconButton(tooltip: _reblogged ? 'Undo boost' : 'Boost',
            icon: Icon(Icons.repeat, color: _reblogged ? Colors.green : null),
            onPressed: () => _act(() => _reblogged ? masto.unboost(s.id) : masto.boost(s.id))),
          Text('$_reblogs'),
          IconButton(tooltip: _favourited ? 'Unlike' : 'Like',
            icon: Icon(_favourited ? Icons.star : Icons.star_border,
              color: _favourited ? Colors.amber : null),
            onPressed: () => _act(() =>
              _favourited ? masto.unfavourite(s.id) : masto.favourite(s.id))),
          Text('$_favourites'),
          const Spacer(),
          IconButton(tooltip: 'Discuss in a group', icon: const Icon(Icons.forum_outlined),
            onPressed: () async {
              try {
                await api.agora.discussPost(s.id);
                if (context.mounted) showAgoraSnack(context, 'Discussion group opened in Chats');
              } catch (e) {
                if (context.mounted) showAgoraSnack(context, 'Failed: $e');
              }
            }),
          SafetyMenu(name: s.label,
            onReport: () => reportContent(context, kind: 'feed_status', targetId: s.id,
              targetUserId: s.authorUserId),
            // An Agora member is blocked through Agora (which mirrors it to chat and feed);
            // an outside feed account only on the feed engine.
            onBlock: () => confirmBlock(context, s.label, () async {
              final uid = s.authorUserId;
              if (uid != null) {
                await api.agora.block(uid);
              } else {
                await masto.block(s.accountId);
              }
              widget.onBlocked?.call();
            })),
        ]),
      ]));
  }
}

class ComposeSheet extends StatefulWidget {
  const ComposeSheet({super.key, this.replyTo});

  final FeedStatus? replyTo;

  @override
  State<ComposeSheet> createState() => _ComposeSheetState();
}

class _ComposeSheetState extends State<ComposeSheet> {
  final _ctrl = TextEditingController();
  bool _sending = false;

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  Future<void> _send() async {
    final text = _ctrl.text.trim();
    if (text.isEmpty) return;
    setState(() => _sending = true);
    final s = AgoraScope.of(context);
    try {
      final r = widget.replyTo;
      if (r == null) {
        await s.agora.createFeedPost(text);
      } else if (await ensureFeedToken(context)) {
        await s.mastodon.post(text, inReplyToId: r.id);
      } else {
        if (mounted) setState(() => _sending = false);
        return;
      }
      if (mounted) Navigator.pop(context, true);
    } catch (e) {
      if (mounted) {
        setState(() => _sending = false);
        showAgoraSnack(context, 'Could not post: $e');
      }
    }
  }

  @override
  Widget build(BuildContext context) => Padding(
    padding: EdgeInsets.fromLTRB(16, 16, 16, 16 + MediaQuery.viewInsetsOf(context).bottom),
    child: Column(mainAxisSize: MainAxisSize.min, children: [
      if (widget.replyTo != null) Text('Replying to ${widget.replyTo!.label}'),
      TextField(controller: _ctrl, autofocus: true, maxLines: 5, maxLength: 500,
        decoration: const InputDecoration(hintText: 'Share a thought, a paper, a question')),
      Align(alignment: Alignment.centerRight, child: FilledButton(
        onPressed: _sending ? null : _send, child: const Text('Post'))),
    ]));
}
