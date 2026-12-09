import 'package:material_ui/material_ui.dart';

import '../api/agora_models.dart';
import '../api/mvp_models.dart';
import '../features/features_hub.dart' show askSecondOpinion;
import '../features/launch_features.dart';
import '../services.dart';
import '../widgets/loader.dart';
import '../widgets/safety_menu.dart';
import 'profile.dart';
import '../widgets/agora_glyph.dart';

/// My groups (`GET /v1/groups`). Group chat itself happens in Chats (Zulip).
class GroupsScreen extends StatelessWidget {
  const GroupsScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final api = AgoraScope.of(context).agora;
    return Scaffold(
      appBar: AppBar(title: const Text('Groups')),
      body: AgoraLoader<List<AgoraGroup>>(
        load: api.myGroups,
        builder: (context, groups, reload) => groups.isEmpty
          ? emptyList('You are not in a group yet. Accepted requests and Discuss open groups.')
          : ListView(children: [for (final g in groups) ListTile(
              title: Text(g.name),
              subtitle: Text('${g.memberCount} members · ${groupAiPolicies[g.aiPolicy] ?? g.aiPolicy}'),
              trailing: const Icon(Icons.chevron_right),
              onTap: () => Navigator.of(context).push(MaterialPageRoute<void>(
                builder: (_) => GroupDetailScreen(groupId: g.id))))])));
  }
}

/// Members, AI policy, bots, and the group assistant (ask / summarise).
class GroupDetailScreen extends StatelessWidget {
  const GroupDetailScreen({super.key, required this.groupId});

  final String groupId;

  @override
  Widget build(BuildContext context) {
    final api = AgoraScope.of(context).agora;
    final botsOn = AgoraScope.of(context).launchFeatures.isOn(Feature.bots);
    return AgoraLoader<(AgoraGroup, List<GroupMember>, List<GroupBot>)>(
      load: () async {
        final g = await api.group(groupId);
        final members = await api.groupMembers(groupId);
        List<GroupBot> bots = const [];
        if (botsOn) {
          try {
            bots = await api.groupBots(groupId);
          } on Exception {
            bots = const [];
          }
        }
        return (g, members, bots);
      },
      builder: (context, data, reload) {
        final (g, members, bots) = data;
        final isAdmin = g.myRole == 'admin' || g.myRole == 'owner';
        // Non-core group tools appear only once the server enables them (launch_features.dart).
        final on = AgoraScope.of(context).launchFeatures;
        return Scaffold(
          appBar: AppBar(title: Text(g.name), actions: [
            SafetyMenu(name: 'group', onReport: () => reportContent(context, kind: 'group', targetId: g.id),
              onBlock: () => showAgoraSnack(context, 'To stop seeing a group, leave it.')),
          ]),
          body: ListView(children: [
            if (g.description.isNotEmpty) Padding(padding: const EdgeInsets.all(16),
              child: Text(g.description)),
            if (g.sizeNote != null) ListTile(leading: const AgoraGlyph('group'), title: Text(g.sizeNote!)),
            ListTile(
              leading: const AgoraGlyph('rule'),
              title: const Text('AI policy'),
              subtitle: Text(groupAiPolicies[g.aiPolicy] ?? g.aiPolicy),
              trailing: isAdmin ? const Icon(Icons.edit_outlined) : null,
              onTap: !isAdmin ? null : () async {
                final p = await showDialog<String>(context: context, builder: (c) => SimpleDialog(
                  title: const Text('AI policy'),
                  children: [for (final e in groupAiPolicies.entries) SimpleDialogOption(
                    onPressed: () => Navigator.pop(c, e.key), child: Text(e.value))]));
                if (p == null || !context.mounted) return;
                try {
                  await api.setGroupAiPolicy(g.id, p);
                } catch (e) {
                  if (context.mounted) showAgoraSnack(context, 'Failed: $e');
                }
                await reload();
              }),
            if (on.isOn(Feature.agents)) ListTile(
              leading: const AgoraGlyph('help'),
              title: const Text('Group assistant'),
              subtitle: const Text('Ask a question or get a summary. Answers are labelled AI.'),
              enabled: g.aiPolicy != 'humans_only',
              onTap: () => Navigator.of(context).push(MaterialPageRoute<void>(
                builder: (_) => GroupAssistantScreen(groupId: g.id, groupName: g.name)))),
            if (on.isOn(Feature.secondOpinion)) ListTile(
              leading: const AgoraGlyph('diagnose'),
              title: const Text('Second Opinion'),
              subtitle: const Text('Ask a teammate, then an expert, to check something'),
              onTap: () => askSecondOpinion(context, contextKind: 'group', groupId: g.id)),
            const Divider(),
            Padding(padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
              child: Text('Members (${members.length})', style: Theme.of(context).textTheme.titleSmall)),
            for (final m in members) ListTile(
              title: Text(m.displayName.isEmpty ? m.userId : m.displayName),
              subtitle: Text(m.role),
              trailing: m.isAgent ? const Chip(label: Text('AI agent')) : null,
              onTap: () => Navigator.of(context).push(MaterialPageRoute<void>(
                builder: (_) => ProfileScreen(userId: m.userId)))),
            if (on.isOn(Feature.bots)) ...[
            const Divider(),
            Padding(padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
              child: Text('Bots (${bots.length})', style: Theme.of(context).textTheme.titleSmall)),
            for (final b in bots) ListTile(
              leading: const AgoraGlyph('machine'),
              title: Text(b.name),
              subtitle: Text([b.label, if (b.commands.isNotEmpty) b.commands.join(', ')].join('\n')),
              isThreeLine: b.commands.isNotEmpty,
              trailing: TextButton(
                onPressed: () async {
                  try {
                    await api.openBotDm(b.id);
                    if (context.mounted) showAgoraSnack(context, 'Conversation with ${b.name} is open in Chats.');
                  } catch (e) {
                    if (context.mounted) showAgoraSnack(context, 'Failed: $e');
                  }
                },
                child: Text('Message', semanticsLabel: 'Message ${b.name}'))),
            if (bots.isEmpty) const ListTile(title: Text('No bots installed. Admins add bots on the web.')),
            ],
            const Divider(),
            ListTile(leading: const AgoraGlyph('withdraw'), title: const Text('Leave group'),
              onTap: () async {
                try {
                  await api.leaveGroup(g.id);
                  if (context.mounted) Navigator.pop(context);
                } catch (e) {
                  if (context.mounted) showAgoraSnack(context, 'Failed: $e');
                }
              }),
          ]));
      });
  }
}

class GroupAssistantScreen extends StatefulWidget {
  const GroupAssistantScreen({super.key, required this.groupId, required this.groupName});

  final String groupId;
  final String groupName;

  @override
  State<GroupAssistantScreen> createState() => _GroupAssistantScreenState();
}

class _GroupAssistantScreenState extends State<GroupAssistantScreen> {
  final _q = TextEditingController();
  final List<(String, AssistantAnswer?)> _log = [];
  bool _busy = false;
  bool _post = false;

  @override
  void dispose() {
    _q.dispose();
    super.dispose();
  }

  Future<void> _run(Future<AssistantAnswer> Function() call, String asked) async {
    setState(() { _busy = true; _log.add((asked, null)); });
    try {
      final a = await call();
      setState(() => _log[_log.length - 1] = (asked, a));
    } catch (e) {
      setState(() => _log[_log.length - 1] =
        (asked, AssistantAnswer(answer: 'Failed: $e', label: 'error')));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final api = AgoraScope.of(context).agora;
    return Scaffold(
      appBar: AppBar(title: Text('Assistant · ${widget.groupName}')),
      body: Column(children: [
        Expanded(child: ListView(padding: const EdgeInsets.all(16), children: [
          for (final (q, a) in _log) ...[
            Align(alignment: Alignment.centerRight, child: Card(child: Padding(
              padding: const EdgeInsets.all(12), child: Text(q)))),
            if (a == null) const LinearProgressIndicator()
            else Card(color: Theme.of(context).colorScheme.secondaryContainer, child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(a.label, key: const Key('ai-label'),
                  style: Theme.of(context).textTheme.labelSmall),
                Text(a.answer),
              ]))),
          ],
        ])),
        SwitchListTile(value: _post, onChanged: (v) => setState(() => _post = v),
          title: const Text('Post the answer to the group chat')),
        Padding(padding: const EdgeInsets.fromLTRB(8, 0, 8, 8), child: Row(children: [
          Expanded(child: TextField(controller: _q, maxLength: 4000,
            decoration: const InputDecoration(hintText: 'Ask the group assistant'))),
          IconButton(tooltip: 'Summarise', icon: const Icon(Icons.summarize_outlined),
            onPressed: _busy ? null : () => _run(() => api.summariseGroup(widget.groupId), 'Summarise')),
          IconButton(tooltip: 'Ask', icon: const Icon(Icons.send),
            onPressed: _busy ? null : () {
              final t = _q.text.trim();
              if (t.isEmpty) return;
              _q.clear();
              _run(() => api.askGroupAssistant(widget.groupId, t, post: _post), t);
            }),
        ])),
      ]));
  }
}
