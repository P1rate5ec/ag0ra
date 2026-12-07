import 'package:material_ui/material_ui.dart';

import '../api/mastodon.dart';
import '../services.dart';
import '../widgets/loader.dart';
import '../widgets/safety_menu.dart';

/// Home feed: Mastodon home timeline (chronological; "For You" ranker later).
class HomeFeedScreen extends StatefulWidget {
  const HomeFeedScreen({super.key});

  @override
  State<HomeFeedScreen> createState() => _HomeFeedScreenState();
}

class _HomeFeedScreenState extends State<HomeFeedScreen> {
  Key _loaderKey = UniqueKey();

  Future<void> _compose({MastodonStatus? replyTo}) async {
    final posted = await showModalBottomSheet<bool>(context: context, isScrollControlled: true,
      builder: (_) => AgoraScope(services: AgoraScope.of(context),
        child: ComposeSheet(replyTo: replyTo)));
    if (posted == true) setState(() => _loaderKey = UniqueKey());
  }

  bool? _feedConnected;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final mt = AgoraScope.of(context).mastodonTokens;
    if (_feedConnected == null) {
      if (mt == null) {
        _feedConnected = true;
      } else {
        mt.restore().then((ok) { if (mounted) setState(() => _feedConnected = ok); });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final services = AgoraScope.of(context);
    final masto = services.mastodon;
    if (_feedConnected == null) return const Center(child: CircularProgressIndicator());
    if (_feedConnected == false) {
      return Center(child: Padding(padding: const EdgeInsets.all(24), child: Column(
        mainAxisSize: MainAxisSize.min, children: [
          const Text('Connect your feed to see posts from people you follow.', textAlign: TextAlign.center),
          const SizedBox(height: 12),
          FilledButton(onPressed: () async {
            try {
              await services.mastodonTokens!.signIn();
              if (mounted) setState(() => _feedConnected = true);
            } catch (e) {
              if (context.mounted) showAgoraSnack(context, 'Could not connect the feed: $e');
            }
          }, child: const Text('Connect feed')),
        ])));
    }
    return Scaffold(
      floatingActionButton: FloatingActionButton(
        tooltip: 'New post', onPressed: _compose, child: const Icon(Icons.edit)),
      body: AgoraLoader<List<MastodonStatus>>(
        key: _loaderKey,
        load: () => masto.homeTimeline(),
        builder: (context, items, reload) => items.isEmpty
          ? emptyList('Your feed is empty. Follow people you match with to fill it.')
          : ListView.separated(
              itemCount: items.length,
              separatorBuilder: (_, _) => const Divider(height: 1),
              itemBuilder: (context, i) => StatusTile(
                status: items[i], onReply: (s) => _compose(replyTo: s)))));
  }
}

class StatusTile extends StatefulWidget {
  const StatusTile({super.key, required this.status, required this.onReply});

  final MastodonStatus status;
  final void Function(MastodonStatus) onReply;

  @override
  State<StatusTile> createState() => _StatusTileState();
}

class _StatusTileState extends State<StatusTile> {
  late MastodonStatus _s = widget.status.reblog ?? widget.status;

  Future<void> _toggle(Future<MastodonStatus> Function() call) async {
    try {
      final updated = await call();
      if (mounted) setState(() => _s = updated);
    } catch (e) {
      if (mounted) showAgoraSnack(context, 'Failed: $e');
    }
  }

  @override
  Widget build(BuildContext context) {
    final api = AgoraScope.of(context);
    final masto = api.mastodon;
    final boostedBy = widget.status.reblog != null ? widget.status.account.label : null;
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (boostedBy != null) Text('$boostedBy boosted', style: Theme.of(context).textTheme.bodySmall),
        Text('${_s.account.label}  @${_s.account.acct}', style: Theme.of(context).textTheme.titleSmall),
        const SizedBox(height: 4),
        if (_s.spoilerText.isNotEmpty) Text('CW: ${_s.spoilerText}'),
        Text(_s.plainText),
        Row(children: [
          IconButton(tooltip: 'Reply', icon: const Icon(Icons.reply), onPressed: () => widget.onReply(_s)),
          Text('${_s.repliesCount}'),
          IconButton(tooltip: _s.reblogged ? 'Undo boost' : 'Boost',
            icon: Icon(Icons.repeat, color: _s.reblogged ? Colors.green : null),
            onPressed: () => _toggle(() => _s.reblogged ? masto.unboost(_s.id) : masto.boost(_s.id))),
          Text('${_s.reblogsCount}'),
          IconButton(tooltip: _s.favourited ? 'Unlike' : 'Like',
            icon: Icon(_s.favourited ? Icons.star : Icons.star_border,
              color: _s.favourited ? Colors.amber : null),
            onPressed: () => _toggle(() =>
              _s.favourited ? masto.unfavourite(_s.id) : masto.favourite(_s.id))),
          Text('${_s.favouritesCount}'),
          const Spacer(),
          IconButton(tooltip: 'Discuss in a group', icon: const Icon(Icons.forum_outlined),
            onPressed: () async {
              try {
                await api.agora.discussPost(_s.id);
                if (context.mounted) showAgoraSnack(context, 'Discussion group opened in Chats');
              } catch (e) {
                if (context.mounted) showAgoraSnack(context, 'Failed: $e');
              }
            }),
          SafetyMenu(name: _s.account.label,
            onReport: () => reportContent(context, kind: 'feed_status', targetId: _s.id),
            onBlock: () => confirmBlock(context, _s.account.label,
              () => masto.block(_s.account.id))),
        ]),
      ]));
  }
}

class ComposeSheet extends StatefulWidget {
  const ComposeSheet({super.key, this.replyTo});

  final MastodonStatus? replyTo;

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
    final masto = AgoraScope.of(context).mastodon;
    try {
      final r = widget.replyTo;
      await (r == null ? masto.post(text) : masto.reply(r, text));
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
      if (widget.replyTo != null) Text('Replying to @${widget.replyTo!.account.acct}'),
      TextField(controller: _ctrl, autofocus: true, maxLines: 5, maxLength: 500,
        decoration: const InputDecoration(hintText: 'Share a thought, a paper, a question')),
      Align(alignment: Alignment.centerRight, child: FilledButton(
        onPressed: _sending ? null : _send, child: const Text('Post'))),
    ]));
}
