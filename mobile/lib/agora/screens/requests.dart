import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../api/agora_models.dart';
import '../api/mvp_models.dart';
import '../push/push.dart';
import '../services.dart';
import '../widgets/loader.dart';
import 'profile.dart';

/// Requests: incoming (accept / decline), outgoing (withdraw), and
/// interviews opened by accepting (open the Zulip DM, join the Jitsi call,
/// rate the fit afterwards).
///
/// The server keeps no "list my interviews" route (requests/router.py), so
/// interviews returned by accept are remembered on this device.
class RequestsScreen extends StatelessWidget {
  const RequestsScreen({super.key});

  @override
  Widget build(BuildContext context) => const DefaultTabController(
    length: 3,
    child: Column(children: [
      TabBar(tabs: [Tab(text: 'Incoming'), Tab(text: 'Sent'), Tab(text: 'Interviews')]),
      Expanded(child: TabBarView(children: [
        _RequestList(incoming: true),
        _RequestList(incoming: false),
        InterviewList(),
      ])),
    ]));
}

/// Interviews remembered on this device (key `agora.interviews` in the store).
class InterviewMemory {
  static const key = 'agora.interviews';

  static Future<List<(Interview, String)>> load(AgoraServices s) async {
    final raw = await s.store.read(key);
    if (raw == null) return [];
    return [
      for (final e in (jsonDecode(raw) as List).cast<Map<String, Object?>>())
        (Interview.fromJson(e), (e['other_user_id'] as String?) ?? ''),
    ];
  }

  static Future<void> add(AgoraServices s, Interview iv, String otherUserId) async {
    final raw = await s.store.read(key);
    final list = raw == null ? <Object?>[] : jsonDecode(raw) as List;
    list.add({'id': iv.id, 'kind': iv.kind, 'conversation_id': iv.conversationId,
      'jitsi_url': iv.jitsiUrl, 'rate_due_at': iv.rateDueAt?.toIso8601String(),
      'status': iv.status, 'other_user_id': otherUserId});
    await s.store.write(key, jsonEncode(list));
  }

  static Future<void> remove(AgoraServices s, String id) async {
    final raw = await s.store.read(key);
    if (raw == null) return;
    final list = (jsonDecode(raw) as List).where((e) => (e as Map)['id'] != id).toList();
    await s.store.write(key, jsonEncode(list));
  }
}

Future<void> openJitsi(BuildContext context, String url) async {
  final ok = await launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication);
  if (!ok && context.mounted) showAgoraSnack(context, 'Could not open $url');
}

class _RequestList extends StatelessWidget {
  const _RequestList({required this.incoming});

  final bool incoming;

  @override
  Widget build(BuildContext context) {
    final services = AgoraScope.of(context);
    final api = services.agora;
    return AgoraLoader<List<ConnectRequest>>(
      load: () => incoming ? api.incomingRequests() : api.outgoingRequests(),
      builder: (context, items, reload) {
        final pending = items.where((r) => r.status == 'pending').toList();
        if (pending.isEmpty) {
          return emptyList(incoming ? 'No requests waiting for you.' : 'No pending requests sent.');
        }
        Future<void> run(Future<void> Function() call, String done) async {
          try {
            await call();
            if (context.mounted) showAgoraSnack(context, done);
          } catch (e) {
            if (context.mounted) showAgoraSnack(context, 'Failed: $e');
          }
          await reload();
        }
        Future<void> accept(ConnectRequest r) async {
          try {
            final res = await api.acceptRequest(r.id);
            await InterviewMemory.add(services, res.interview, r.fromUserId);
            if (context.mounted) {
              await showModalBottomSheet<void>(context: context,
                builder: (_) => InterviewSheet(interview: res.interview, otherUserId: r.fromUserId));
            }
          } catch (e) {
            if (context.mounted) showAgoraSnack(context, 'Failed: $e');
          }
          await reload();
        }
        return ListView.separated(
          itemCount: pending.length,
          separatorBuilder: (_, _) => const Divider(height: 1),
          itemBuilder: (context, i) {
            final r = pending[i];
            final other = incoming ? r.fromUserId : r.toUserId;
            return ListTile(
              title: UserName(userId: other),
              subtitle: Text(r.note.isEmpty ? '(no note)' : r.note),
              onTap: () => Navigator.of(context).push(MaterialPageRoute<void>(
                builder: (_) => ProfileScreen(userId: other))),
              trailing: incoming
                ? Row(mainAxisSize: MainAxisSize.min, children: [
                    IconButton(tooltip: 'Decline', icon: const Icon(Icons.close),
                      onPressed: () => run(() => api.declineRequest(r.id), 'Declined')),
                    IconButton(tooltip: 'Accept', icon: const Icon(Icons.check),
                      onPressed: () => accept(r)),
                  ])
                : TextButton(onPressed: () => run(() => api.withdrawRequest(r.id), 'Withdrawn'),
                    child: const Text('Withdraw')));
          });
      });
  }
}

/// After accepting: the chat is in Chats, the call is a Jitsi link.
class InterviewSheet extends StatelessWidget {
  const InterviewSheet({super.key, required this.interview, required this.otherUserId});

  final Interview interview;
  final String otherUserId;

  @override
  Widget build(BuildContext context) {
    final services = AgoraScope.of(context);
    final jitsi = interview.jitsiUrl;
    return SafeArea(child: Padding(padding: const EdgeInsets.all(16), child: Column(
      mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Text('Request accepted', style: Theme.of(context).textTheme.titleLarge),
        const SizedBox(height: 8),
        const Text('A private chat is open for you both. Meet for a short call, '
          'then say whether it was a good fit (they never see your answer).'),
        const SizedBox(height: 16),
        FilledButton.icon(icon: const Icon(Icons.chat_bubble_outline),
          label: const Text('Open the chat'),
          onPressed: () {
            Navigator.of(context).popUntil((r) => r.isFirst);
            services.push.openTab(AgoraTab.chats);
          }),
        if (jitsi != null) OutlinedButton.icon(icon: const Icon(Icons.videocam_outlined),
          label: const Text('Join the video call'), onPressed: () => openJitsi(context, jitsi)),
      ])));
  }
}

class InterviewList extends StatefulWidget {
  const InterviewList({super.key});

  @override
  State<InterviewList> createState() => _InterviewListState();
}

class _InterviewListState extends State<InterviewList> {
  @override
  Widget build(BuildContext context) {
    final services = AgoraScope.of(context);
    return AgoraLoader<List<(Interview, String)>>(
      load: () => InterviewMemory.load(services),
      builder: (context, items, reload) {
        if (items.isEmpty) return emptyList('Interviews you accept appear here.');
        return ListView(children: [for (final (iv, other) in items) ListTile(
          title: UserName(userId: other),
          subtitle: Text(iv.rateDueAt == null ? 'Interview'
            : 'Rate the fit by ${iv.rateDueAt!.toLocal().toString().substring(0, 16)}'),
          trailing: Row(mainAxisSize: MainAxisSize.min, children: [
            if (iv.jitsiUrl != null) IconButton(tooltip: 'Join call',
              icon: const Icon(Icons.videocam_outlined),
              onPressed: () => openJitsi(context, iv.jitsiUrl!)),
            TextButton(child: const Text('Rate fit'), onPressed: () async {
              final rated = await showDialog<bool>(context: context,
                builder: (_) => FitRatingDialog(interviewId: iv.id));
              if (rated == true) {
                await InterviewMemory.remove(services, iv.id);
                await reload();
              }
            }),
          ]))]);
      });
  }
}

/// Private good-fit rating (`POST /requests/interviews/{id}/rate`).
class FitRatingDialog extends StatefulWidget {
  const FitRatingDialog({super.key, required this.interviewId});

  final String interviewId;

  @override
  State<FitRatingDialog> createState() => _FitRatingDialogState();
}

class _FitRatingDialogState extends State<FitRatingDialog> {
  bool? _fit;
  final _note = TextEditingController();

  @override
  void dispose() {
    _note.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Was it a good fit?'),
    content: Column(mainAxisSize: MainAxisSize.min, children: [
      const Text('Only you see this answer.'),
      SegmentedButton<bool>(
        emptySelectionAllowed: true,
        segments: const [
          ButtonSegment(value: true, label: Text('Good fit')),
          ButtonSegment(value: false, label: Text('Not a fit')),
        ],
        selected: {?_fit},
        onSelectionChanged: (s) => setState(() => _fit = s.isEmpty ? null : s.first)),
      TextField(controller: _note, maxLength: 1000, maxLines: 2,
        decoration: const InputDecoration(hintText: 'Private note (optional)')),
    ]),
    actions: [
      TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Later')),
      FilledButton(onPressed: _fit == null ? null : () async {
        try {
          await AgoraScope.of(context).agora.rateInterview(widget.interviewId,
            goodFit: _fit!, note: _note.text.trim());
          if (context.mounted) Navigator.pop(context, true);
        } catch (e) {
          if (context.mounted) showAgoraSnack(context, 'Failed: $e');
        }
      }, child: const Text('Save')),
    ]);
}

/// Request rows carry user ids only; resolve the display name through
/// `GET /v1/profile/{id}` (cached per session). Falls back to the id.
/// TODO(reconcile): ask the requests module to embed display names instead.
class UserName extends StatelessWidget {
  const UserName({super.key, required this.userId});

  final String userId;

  static final Map<String, Future<String>> _cache = {};

  @override
  Widget build(BuildContext context) {
    final api = AgoraScope.of(context).agora;
    final future = _cache.putIfAbsent(userId, () => api.profileOf(userId)
      .then((p) => p.displayName.isEmpty ? userId : p.displayName)
      .catchError((Object _) {
        _cache.remove(userId);
        return userId;
      }));
    return FutureBuilder<String>(future: future,
      builder: (context, snap) => Text(snap.data ?? userId));
  }
}
