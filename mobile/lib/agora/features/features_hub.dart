import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../screens/requests.dart' show openJitsi;
import '../screens/profile.dart';
import '../services.dart';
import '../widgets/loader.dart';
import 'features_client.dart';
import 'launch_features.dart';
import 'vault_screen.dart';
import '../widgets/agora_glyph.dart';

/// Entry list for the phone-first tools. Only tools whose module GET /v1/features lists are shown (third-pass N3:
/// non-core features are switched off on the server at launch), each with its release-state label
/// (launch_features.dart: one client for on/off and channels).
class FeaturesHub extends StatelessWidget {
  const FeaturesHub({super.key});

  void _go(BuildContext context, Widget w) =>
    Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => w));

  @override
  Widget build(BuildContext context) {
    final on = AgoraScope.of(context).launchFeatures;
    return ListenableBuilder(listenable: on, builder: (context, _) {
      Widget tile(String feature, String glyph, String title, String subtitle, Widget Function() screen) {
        final label = on.labelOf(feature);
        return ListTile(leading: AgoraGlyph(glyph), title: Text(title), subtitle: Text(subtitle),
          trailing: label == null ? null : Chip(label: Text(label)),
          onTap: () => _go(context, screen()));
      }
      final tiles = <Widget>[
        if (on.isOn(Feature.overMyShoulder)) tile(Feature.overMyShoulder, 'shoulder', 'Over My Shoulder',
          'Live help on an instrument or setup, by video', () => const OverMyShoulderScreen()),
        if (on.isOn(Feature.secondOpinion)) tile(Feature.secondOpinion, 'diagnose', 'Second Opinion',
          'Ask a teammate or an expert to check something', () => const SecondOpinionScreen()),
        if (on.isOn(Feature.missingPiece)) tile(Feature.missingPiece, 'lack', 'Missing Piece',
          'People looking for your skill', () => const MissingPieceInboxScreen()),
        if (on.isOn(Feature.coldRead)) tile(Feature.coldRead, 'read', 'Cold Read',
          'Read an abstract for 60 seconds, then say what you understood', () => const ColdReadInvitationsScreen()),
        if (on.isOn(Feature.frontDesk)) tile(Feature.frontDesk, 'receive', 'Front Desk',
          'Answer questions about your papers', () => const FrontDeskScreen()),
        if (on.isOn(Feature.vault)) tile(Feature.vault, 'storehouse', 'Idea Vault',
          'Encrypted notes with a timestamp', () => const VaultScreen()),
        if (on.anyOn(const [Feature.workspaces, Feature.payments, Feature.escrow]))
          const ListTile(leading: AgoraGlyph('place'), title: Text('Workspaces and payments'),
            subtitle: Text('View-only on the phone; purchases and deals are made on the web.')),
      ];
      return Scaffold(
        appBar: AppBar(title: const Text('Tools')),
        body: tiles.isEmpty
          ? const Center(child: Padding(padding: EdgeInsets.all(24),
              child: Text('More tools open in waves, after they are tested.')))
          // Collision of the Week (matching, core) sits on top whenever there is a tool to show.
          : ListView(children: [const CollisionCard(), ...tiles]));
    });
  }
}

/// Collision of the Week: one surprising cross-field match.
class CollisionCard extends StatelessWidget {
  const CollisionCard({super.key});

  @override
  Widget build(BuildContext context) {
    final c = AgoraScope.of(context).features;
    return SizedBox(height: 170, child: AgoraLoader<Collision>(
      load: c.collision,
      builder: (context, col, reload) => Card(margin: const EdgeInsets.all(12), child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Collision of the Week', style: Theme.of(context).textTheme.titleMedium),
          if (!col.optedIn) ...[
            const Text('One surprising person from another field, once a week.'),
            TextButton(onPressed: () async {
              await c.setCollisionOptIn(true);
              await reload();
            }, child: const Text('Turn on')),
          ] else if (col.userId == null)
            const Text('No collision this week yet.')
          else ...[
            Text(col.displayName ?? col.userId!, style: Theme.of(context).textTheme.titleSmall),
            if (col.bridge != null) Text(col.bridge!, maxLines: 2, overflow: TextOverflow.ellipsis),
            TextButton(onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(
              builder: (_) => ProfileScreen(userId: col.userId))), child: const Text('View profile')),
          ],
        ])))));
  }
}

class OverMyShoulderScreen extends StatefulWidget {
  const OverMyShoulderScreen({super.key});

  @override
  State<OverMyShoulderScreen> createState() => _OverMyShoulderScreenState();
}

class _OverMyShoulderScreenState extends State<OverMyShoulderScreen> {
  final _instrument = TextEditingController();
  final _problem = TextEditingController();
  bool _onCall = false;
  int _reload = 0;

  @override
  void dispose() {
    _instrument.dispose();
    _problem.dispose();
    super.dispose();
  }

  Future<void> _join(Future<VideoSession> Function() get) async {
    try {
      final s = await get();
      // The room opens with the rear camera hint (jitsi.py camera_hint=rear);
      // switching cameras is in Jitsi's own UI.
      if (mounted) await openJitsi(context, s.url);
    } catch (e) {
      if (mounted) showAgoraSnack(context, 'Failed: $e');
    }
  }

  @override
  Widget build(BuildContext context) {
    final c = AgoraScope.of(context).features;
    return Scaffold(
      appBar: AppBar(title: const Text('Over My Shoulder')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        SwitchListTile(key: const Key('oms-on-call'), value: _onCall,
          title: const Text('On call now (2 hours)'),
          subtitle: const Text('Get pinged when someone needs help with your instruments'),
          onChanged: (v) async {
            try {
              await c.setOnCall(v ? 120 : 0);
              setState(() => _onCall = v);
            } catch (e) {
              if (context.mounted) showAgoraSnack(context, 'Failed: $e');
            }
          }),
        const Divider(),
        Text('Ask for help', style: Theme.of(context).textTheme.titleMedium),
        TextField(controller: _instrument, decoration: const InputDecoration(labelText: 'Instrument or setup')),
        TextField(controller: _problem, maxLength: 300, decoration: const InputDecoration(labelText: 'What is wrong?')),
        FilledButton(onPressed: () async {
          if (_instrument.text.trim().isEmpty || _problem.text.trim().isEmpty) return;
          try {
            final r = await c.requestHelp(instrument: _instrument.text.trim(), problem: _problem.text.trim());
            _problem.clear();
            if (context.mounted) {
              showAgoraSnack(context, 'Looking for a helper. ${r.notices.isEmpty ? '' : r.notices.first}');
            }
            setState(() => _reload++);
          } catch (e) {
            if (context.mounted) showAgoraSnack(context, 'Failed: $e');
          }
        }, child: const Text('Request help')),
        const SizedBox(height: 16),
        SizedBox(height: 400, child: AgoraLoader<(List<HelpRequest>, List<HelpRequest>)>(
          key: ValueKey(_reload),
          load: () async => (await c.myHelpRequests(), await c.helpPings()),
          builder: (context, data, reload) {
            final (mine, pings) = data;
            return ListView(children: [
              for (final r in pings) ListTile(
                leading: const AgoraGlyph('report'),
                title: Text('${r.instrument}: ${r.problem}'),
                subtitle: Text('Asked for help · ${r.pingStatus ?? r.state}'),
                trailing: r.pingStatus == 'accepted' || r.youAreHelper
                  ? TextButton(child: const Text('Join video'), onPressed: () => _join(() => c.helpSession(r.id)))
                  : Row(mainAxisSize: MainAxisSize.min, children: [
                      IconButton(tooltip: 'Decline', icon: const Icon(Icons.close),
                        onPressed: () async { await c.declineHelp(r.id); await reload(); }),
                      IconButton(tooltip: 'Help now', icon: const Icon(Icons.videocam),
                        onPressed: () => _join(() => c.acceptHelp(r.id))),
                    ])),
              for (final r in mine) ListTile(
                title: Text('${r.instrument}: ${r.problem}'),
                subtitle: Text('Your request · ${r.state}'),
                trailing: r.state == 'matched'
                  ? TextButton(child: const Text('Join video'), onPressed: () => _join(() => c.helpSession(r.id)))
                  : null),
            ]);
          })),
      ]));
  }
}

class SecondOpinionScreen extends StatelessWidget {
  const SecondOpinionScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final c = AgoraScope.of(context).features;
    return Scaffold(
      appBar: AppBar(title: const Text('Second Opinion')),
      floatingActionButton: Builder(builder: (context) => FloatingActionButton.extended(
        icon: const Icon(Icons.help_outline), label: const Text('Ask'),
        onPressed: () => askSecondOpinion(context))),
      body: AgoraLoader<List<SecondOpinionItem>>(
        load: c.secondOpinionInbox,
        builder: (context, items, _) => items.isEmpty
          ? emptyList('Nobody has asked you for a second opinion.')
          : ListView(children: [for (final i in items) ListTile(
              title: Text(i.question ?? i.teaser),
              subtitle: Text(i.confidential ? 'Confidential · claim on the web to read it' : i.state))])));
  }
}

/// The Second Opinion button: one question, sent up the ladder
/// (teammates first, then experts). Paid steps are approved on the web.
Future<void> askSecondOpinion(BuildContext context, {String contextKind = 'other',
    String? contextId, String? groupId}) async {
  final ctl = TextEditingController();
  final q = await showDialog<String>(context: context, builder: (c) => AlertDialog(
    title: const Text('Ask for a second opinion'),
    content: TextField(controller: ctl, maxLines: 5, maxLength: 8000,
      decoration: const InputDecoration(hintText: 'What should someone check?')),
    actions: [
      TextButton(onPressed: () => Navigator.pop(c), child: const Text('Cancel')),
      FilledButton(onPressed: () => Navigator.pop(c, ctl.text.trim()), child: const Text('Ask')),
    ]));
  ctl.dispose();
  if (q == null || q.isEmpty || !context.mounted) return;
  try {
    await AgoraScope.of(context).features.askSecondOpinion(q,
      contextKind: contextKind, contextId: contextId, groupId: groupId);
    if (context.mounted) showAgoraSnack(context, 'Asked. You will be notified when someone answers.');
  } catch (e) {
    if (context.mounted) showAgoraSnack(context, 'Failed: $e');
  }
}

class MissingPieceInboxScreen extends StatelessWidget {
  const MissingPieceInboxScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final c = AgoraScope.of(context).features;
    return Scaffold(
      appBar: AppBar(title: const Text('Missing Piece')),
      body: AgoraLoader<List<MissingPiecePing>>(
        load: c.missingPieceInbox,
        builder: (context, items, reload) => items.isEmpty
          ? emptyList('No one is looking for your skills right now.')
          : ListView(children: [for (final p in items) Card(margin: const EdgeInsets.all(8), child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(p.title, style: Theme.of(context).textTheme.titleMedium),
                if (p.description.isNotEmpty) Text(p.description),
                if (p.skills.isNotEmpty) Text('Needs: ${p.skills.join(', ')}'),
                if (p.why.isNotEmpty) Text('Why you: ${p.why}', style: Theme.of(context).textTheme.bodySmall),
                if (p.myStatus != 'pinged') Text('You answered: ${p.myStatus}')
                else Row(children: [
                  TextButton(child: const Text('Not for me'), onPressed: () async {
                    await c.respondMissingPiece(p.requestId, 'decline');
                    await reload();
                  }),
                  FilledButton(child: const Text('I can help'), onPressed: () async {
                    await c.respondMissingPiece(p.requestId, 'help');
                    await reload();
                  }),
                ]),
              ])))])));
  }
}

class ColdReadInvitationsScreen extends StatelessWidget {
  const ColdReadInvitationsScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final c = AgoraScope.of(context).features;
    return Scaffold(
      appBar: AppBar(title: const Text('Cold Read')),
      body: AgoraLoader<List<Map<String, Object?>>>(
        load: c.coldReadInvitations,
        builder: (context, items, _) => items.isEmpty
          ? emptyList('No abstracts waiting for a cold read.')
          : ListView(children: [for (final i in items) ListTile(
              title: const Text('Abstract to read'),
              subtitle: Text('${i['status'] ?? ''} · you get ${i['window_seconds'] ?? 60} seconds'),
              onTap: () => Navigator.of(context).push(MaterialPageRoute<void>(
                builder: (_) => ColdReadScreen(assignmentId: '${i['assignment_id']}'))))])));
  }
}

/// Reads for [ColdReadOpen.windowSeconds] (60), then the text is hidden and
/// the four questions are answered from memory.
class ColdReadScreen extends StatefulWidget {
  const ColdReadScreen({super.key, required this.assignmentId});

  final String assignmentId;

  @override
  State<ColdReadScreen> createState() => _ColdReadScreenState();
}

class _ColdReadScreenState extends State<ColdReadScreen> {
  ColdReadOpen? _open;
  int _left = 0;
  Timer? _timer;
  final _ans = {for (final k in ['about', 'found', 'matters', 'confused']) k: TextEditingController()};

  @override
  void dispose() {
    _timer?.cancel();
    for (final c in _ans.values) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _start() async {
    try {
      final o = await AgoraScope.of(context).features.openColdRead(widget.assignmentId);
      setState(() { _open = o; _left = o.windowSeconds; });
      _timer = Timer.periodic(const Duration(seconds: 1), (t) {
        setState(() => _left--);
        if (_left <= 0) t.cancel();
      });
    } catch (e) {
      if (mounted) showAgoraSnack(context, 'Failed: $e');
    }
  }

  static const _labels = {
    'about': 'What is it about?', 'found': 'What did they find?',
    'matters': 'Why does it matter?', 'confused': 'What confused you?',
  };

  @override
  Widget build(BuildContext context) {
    final o = _open;
    return Scaffold(
      appBar: AppBar(title: const Text('Cold Read')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        if (o == null) ...[
          const Text('You will see the abstract for 60 seconds. Then it disappears and you say what you '
            'understood. The text is confidential.'),
          const SizedBox(height: 12),
          FilledButton(onPressed: _start, child: const Text('Start reading')),
        ] else if (_left > 0) ...[
          Text('$_left s', key: const Key('coldread-timer'), style: Theme.of(context).textTheme.headlineMedium),
          LinearProgressIndicator(value: _left / o.windowSeconds),
          const SizedBox(height: 12),
          if (o.title.isNotEmpty) Text(o.title, style: Theme.of(context).textTheme.titleMedium),
          Text(o.text),
        ] else ...[
          for (final e in _labels.entries) TextField(controller: _ans[e.key], maxLines: 3, maxLength: 2500,
            decoration: InputDecoration(labelText: e.value)),
          FilledButton(onPressed: () async {
            try {
              await AgoraScope.of(context).features.answerColdRead(o.assignmentId,
                about: _ans['about']!.text, found: _ans['found']!.text,
                matters: _ans['matters']!.text, confused: _ans['confused']!.text);
              if (context.mounted) Navigator.pop(context);
            } catch (e) {
              if (context.mounted) showAgoraSnack(context, 'Failed: $e');
            }
          }, child: const Text('Send')),
        ],
      ]));
  }
}

/// Front Desk: the author answers escalated questions from the phone.
class FrontDeskScreen extends StatelessWidget {
  const FrontDeskScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final c = AgoraScope.of(context).features;
    return Scaffold(
      appBar: AppBar(title: const Text('Front Desk')),
      body: AgoraLoader<List<(Desk, List<DeskQuestion>)>>(
        load: () async => [for (final d in await c.myDesks())
          (d, (await c.deskQuestions(d.id)).where((q) => q.waitingForAuthor).toList())],
        builder: (context, desks, reload) => desks.isEmpty
          ? emptyList('You have no Front Desk. Create one on the web.')
          : ListView(children: [for (final (d, qs) in desks) ...[
              ListTile(title: Text(d.title), subtitle: Text('${qs.length} waiting for you')),
              for (final q in qs) ListTile(
                title: Text(q.text),
                trailing: const Icon(Icons.reply),
                onTap: () async {
                  final ctl = TextEditingController();
                  final text = await showDialog<String>(context: context, builder: (ctx) => AlertDialog(
                    title: const Text('Your answer'),
                    content: TextField(controller: ctl, maxLines: 6, maxLength: 4000),
                    actions: [
                      TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
                      FilledButton(onPressed: () => Navigator.pop(ctx, ctl.text.trim()), child: const Text('Send')),
                    ]));
                  ctl.dispose();
                  if (text == null || text.isEmpty) return;
                  try {
                    await c.answerDeskQuestion(d.id, q.id, text);
                  } catch (e) {
                    if (context.mounted) showAgoraSnack(context, 'Failed: $e');
                  }
                  await reload();
                }),
            ]])));
  }
}

/// Assists received, shown on profiles (`GET /assists/user/{id}`).
class AssistsBadge extends StatelessWidget {
  const AssistsBadge({super.key, required this.userId});

  final String userId;

  @override
  Widget build(BuildContext context) => FutureBuilder<AssistSummary>(
    future: AgoraScope.of(context).features.assistsFor(userId),
    builder: (context, snap) {
      final s = snap.data;
      if (s == null || s.count == 0) return const SizedBox.shrink();
      return ListTile(
        leading: const AgoraGlyph('aid'),
        title: Text('${s.count} recognised assists'),
        subtitle: s.byKind.isEmpty ? null
          : Text([for (final e in s.byKind.entries) '${e.key} ${e.value}'].join(' · ')));
    });
}
