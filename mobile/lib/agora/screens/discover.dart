import 'package:material_ui/material_ui.dart';

import '../api/agora_client.dart';
import '../api/agora_models.dart';
import '../services.dart';
import '../widgets/loader.dart';
import 'profile.dart';

/// Discover: one suggestion card at a time, swipe right to save, left to
/// skip, or press Connect to send a request with a short note.
class DiscoverScreen extends StatefulWidget {
  const DiscoverScreen({super.key});

  @override
  State<DiscoverScreen> createState() => _DiscoverScreenState();
}

class _DiscoverScreenState extends State<DiscoverScreen> {
  List<MatchSuggestion>? _cards;
  Object? _error;
  bool _loading = false;

  AgoraClient get _api => AgoraScope.of(context).agora;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_cards == null && !_loading) _load();
  }

  Future<void> _load() async {
    setState(() { _loading = true; _error = null; });
    try {
      final cards = await _api.suggestions(limit: 20);
      if (!mounted) return;
      setState(() => _cards = cards);
    } catch (e) {
      if (!mounted) return;
      setState(() => _error = e);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _pop(MatchSuggestion card) {
    setState(() => _cards = [...?_cards]..remove(card));
  }

  Future<void> _act(MatchSuggestion card, Future<void> Function() call, String done) async {
    _pop(card);
    try {
      await call();
      if (mounted) showAgoraSnack(context, done);
    } catch (e) {
      if (!mounted) return;
      showAgoraSnack(context, 'Failed: $e');
      setState(() => _cards = [card, ...?_cards]);
    }
  }

  Future<void> skip(MatchSuggestion c) =>
    _act(c, () => _api.skipSuggestion(c.userId), 'Skipped ${c.displayName}');

  Future<void> save(MatchSuggestion c) =>
    _act(c, () => _api.saveSuggestion(c.userId), 'Saved ${c.displayName}');

  Future<void> connect(MatchSuggestion c) async {
    final note = await showDialog<String>(context: context,
      builder: (_) => ConnectNoteDialog(name: c.displayName));
    if (note == null || !mounted) return;
    await _act(c, () => _api.sendRequest(c.userId, note: note),
      'Request sent to ${c.displayName}');
  }

  @override
  Widget build(BuildContext context) {
    if (_loading && _cards == null) return const Center(child: CircularProgressIndicator());
    if (_error != null && _cards == null) {
      return Center(child: Column(mainAxisSize: MainAxisSize.min, children: [
        Text('Could not load suggestions: $_error'),
        TextButton(onPressed: _load, child: const Text('Try again')),
      ]));
    }
    final cards = _cards ?? const [];
    if (cards.isEmpty) {
      return Center(child: Padding(padding: const EdgeInsets.all(32),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          const Text('No more suggestions right now. Adding papers or topics to '
            'your profile gives matching more to work with.',
            textAlign: TextAlign.center),
          TextButton(onPressed: _load, child: const Text('Refresh')),
        ])));
    }
    final card = cards.first;
    return Column(children: [
      Expanded(child: Padding(
        padding: const EdgeInsets.all(16),
        child: Dismissible(
          key: ValueKey('match-${card.userId}'),
          onDismissed: (dir) => dir == DismissDirection.startToEnd ? save(card) : skip(card),
          background: const _SwipeHint(icon: Icons.bookmark, label: 'Save', left: true),
          secondaryBackground: const _SwipeHint(icon: Icons.close, label: 'Skip', left: false),
          child: MatchCard(suggestion: card, onOpen: () => Navigator.of(context).push(
            MaterialPageRoute<void>(builder: (_) => ProfileScreen(userId: card.userId))))))),
      Padding(
        padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
        child: Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
          OutlinedButton.icon(key: const Key('discover-skip'), onPressed: () => skip(card),
            icon: const Icon(Icons.close), label: const Text('Skip')),
          OutlinedButton.icon(key: const Key('discover-save'), onPressed: () => save(card),
            icon: const Icon(Icons.bookmark_border), label: const Text('Save')),
          FilledButton.icon(key: const Key('discover-connect'), onPressed: () => connect(card),
            icon: const Icon(Icons.handshake_outlined), label: const Text('Connect')),
        ])),
    ]);
  }
}

class MatchCard extends StatelessWidget {
  const MatchCard({super.key, required this.suggestion, this.onOpen});

  final MatchSuggestion suggestion;
  final VoidCallback? onOpen;

  @override
  Widget build(BuildContext context) {
    final s = suggestion;
    final theme = Theme.of(context);
    return Card(
      elevation: 2,
      child: InkWell(onTap: onOpen, child: Padding(
        padding: const EdgeInsets.all(20),
        child: ListView(children: [
          Text(s.displayName, style: theme.textTheme.headlineSmall),
          if (s.fields.isNotEmpty) Text(s.fields.join(' · '), style: theme.textTheme.bodyMedium),
          if (s.crossField) Padding(padding: const EdgeInsets.only(top: 8),
            child: Align(alignment: Alignment.centerLeft,
              child: Chip(avatar: const Icon(Icons.call_split, size: 16),
                label: const Text('Cross-field match')))),
          const SizedBox(height: 16),
          Text('Why you match', style: theme.textTheme.titleSmall),
          const SizedBox(height: 4),
          Text(s.why.isNotEmpty ? s.why : 'Similar research interests'),
          if (s.sharedMethods.isNotEmpty) ...[
            const SizedBox(height: 12),
            Text('Shared methods', style: theme.textTheme.titleSmall),
            Wrap(spacing: 6, children: [for (final m in s.sharedMethods) Chip(label: Text(m))]),
          ],
          if (s.sharedTopics.isNotEmpty) ...[
            const SizedBox(height: 12),
            Text('Shared topics', style: theme.textTheme.titleSmall),
            Wrap(spacing: 6, children: [for (final t in s.sharedTopics) Chip(label: Text(t))]),
          ],
        ]))));
  }
}

class _SwipeHint extends StatelessWidget {
  const _SwipeHint({required this.icon, required this.label, required this.left});

  final IconData icon;
  final String label;
  final bool left;

  @override
  Widget build(BuildContext context) => Container(
    alignment: left ? Alignment.centerLeft : Alignment.centerRight,
    padding: const EdgeInsets.symmetric(horizontal: 24),
    child: Column(mainAxisSize: MainAxisSize.min, children: [Icon(icon, size: 40), Text(label)]));
}

/// Asks for the short note that goes with a connect request (max 600 chars,
/// matching requests/router.py RequestIn).
class ConnectNoteDialog extends StatefulWidget {
  const ConnectNoteDialog({super.key, required this.name});

  final String name;

  @override
  State<ConnectNoteDialog> createState() => _ConnectNoteDialogState();
}

class _ConnectNoteDialogState extends State<ConnectNoteDialog> {
  final _ctrl = TextEditingController();

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: Text('Connect with ${widget.name}'),
    content: TextField(key: const Key('connect-note'), controller: _ctrl,
      maxLength: 600, maxLines: 4,
      decoration: const InputDecoration(hintText: 'A short note: why connect?')),
    actions: [
      TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
      FilledButton(key: const Key('connect-send'),
        onPressed: () => Navigator.pop(context, _ctrl.text.trim()),
        child: const Text('Send request')),
    ]);
}
