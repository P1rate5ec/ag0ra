import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../api/agora_models.dart';
import '../api/mvp_models.dart';
import '../services.dart';
import '../widgets/loader.dart';
import 'about.dart';
import 'policy.dart';
import '../widgets/agora_glyph.dart';

/// Settings: per-field visibility, AI opt-in, notification preferences,
/// data export, delete account, sign out, policy and About.
class SettingsScreen extends StatelessWidget {
  const SettingsScreen({super.key});

  void _go(BuildContext context, Widget w) =>
    Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => w));

  @override
  Widget build(BuildContext context) {
    final s = AgoraScope.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Settings')),
      body: ListView(children: [
        ListTile(leading: const AgoraGlyph('key'), title: const Text('Profile visibility'),
          subtitle: const Text('Who sees each field'), onTap: () => _go(context, const VisibilityScreen())),
        ListTile(leading: const AgoraGlyph('know'), title: const Text('AI features'),
          subtitle: const Text('Opt in or out'), onTap: () => _go(context, const AiSettingsScreen())),
        ListTile(leading: const AgoraGlyph('report'), title: const Text('Notifications'),
          onTap: () => _go(context, const NotificationPrefsScreen())),
        const Divider(),
        ListTile(leading: const AgoraGlyph('resources'), title: const Text('Export my data'),
          onTap: () async {
            try {
              final data = await s.agora.exportMyData();
              if (!context.mounted) return;
              await Clipboard.setData(ClipboardData(text: const JsonEncoder.withIndent('  ').convert(data)));
              if (context.mounted) showAgoraSnack(context, 'Export copied to the clipboard');
            } catch (e) {
              if (context.mounted) showAgoraSnack(context, 'Failed: $e');
            }
          }),
        ListTile(leading: const AgoraGlyph('erase'), title: const Text('Delete my account'),
          textColor: Theme.of(context).colorScheme.error,
          onTap: () => confirmDeleteAccount(context)),
        const Divider(),
        ListTile(leading: const AgoraGlyph('protect'), title: const Text('Community rules and safety contact'),
          onTap: () => _go(context, const ModerationPolicyScreen())),
        ListTile(leading: const AgoraGlyph('star'), title: const Text('About Agora'),
          onTap: () => _go(context, const AboutAgoraScreen())),
        ListTile(leading: const AgoraGlyph('withdraw'), title: const Text('Sign out'),
          onTap: () async {
            await s.push.stop();
            await s.mastodonTokens?.signOut();
            await s.tokens.signOut();
            if (context.mounted) Navigator.of(context).popUntil((r) => r.isFirst);
          }),
      ]));
  }
}

/// Two confirmations; the server deletes the account and all module data.
Future<void> confirmDeleteAccount(BuildContext context) async {
  final s = AgoraScope.of(context);
  final ok = await showDialog<bool>(context: context, builder: (c) => AlertDialog(
    title: const Text('Delete your account?'),
    content: const Text('This removes your profile, requests, groups membership, chat and feed '
      'accounts. It cannot be undone. Export your data first if you want a copy.'),
    actions: [
      TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
      FilledButton(key: const Key('confirm-delete'),
        onPressed: () => Navigator.pop(c, true), child: const Text('Delete')),
    ]));
  if (ok != true || !context.mounted) return;
  try {
    await s.agora.deleteAccount();
    await s.push.stop();
    await s.tokens.signOut();
    if (context.mounted) Navigator.of(context).popUntil((r) => r.isFirst);
  } catch (e) {
    if (context.mounted) showAgoraSnack(context, 'Failed: $e');
  }
}

String fieldLabel(String f) => f.replaceAll('_', ' ').replaceFirstMapped(
  RegExp('^.'), (m) => m[0]!.toUpperCase());

class VisibilityScreen extends StatelessWidget {
  const VisibilityScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final api = AgoraScope.of(context).agora;
    return Scaffold(
      appBar: AppBar(title: const Text('Profile visibility')),
      body: AgoraLoader<AgoraProfile>(
        load: api.myProfile,
        builder: (context, p, reload) => ListView(children: [
          const Padding(padding: EdgeInsets.all(16), child: Text(
            'Public: anyone. Followers: people who follow you. Matches: people you are connected with. '
            'Private: only you.')),
          for (final f in profileContentFields) ListTile(
            title: Text(fieldLabel(f)),
            trailing: DropdownButton<String>(
              key: Key('vis-$f'),
              value: visibilityLevels.contains(p.visibility[f]) ? p.visibility[f] : 'private',
              items: [for (final l in visibilityLevels) DropdownMenuItem(value: l, child: Text(l))],
              onChanged: (l) async {
                if (l == null) return;
                try {
                  await api.setVisibility({f: l});
                } catch (e) {
                  if (context.mounted) showAgoraSnack(context, 'Failed: $e');
                }
                await reload();
              })),
        ])));
  }
}

class AiSettingsScreen extends StatelessWidget {
  const AiSettingsScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final api = AgoraScope.of(context).agora;
    return Scaffold(
      appBar: AppBar(title: const Text('AI features')),
      body: AgoraLoader<AgentSettings>(
        load: api.agentSettings,
        builder: (context, st, reload) {
          Future<void> set(Future<void> Function() call) async {
            try {
              await call();
            } catch (e) {
              if (context.mounted) showAgoraSnack(context, 'Failed: $e');
            }
            await reload();
          }
          return ListView(children: [
            const Padding(padding: EdgeInsets.all(16), child: Text(
              'AI is off unless you turn it on. AI output is always labelled, and an AI never '
              'acts for you without your approval.')),
            SwitchListTile(key: const Key('ai-opt-in'), value: st.aiOptIn,
              title: const Text('Use AI features (personal assistant, briefs)'),
              onChanged: (v) => set(() => api.updateAgentSettings(aiOptIn: v))),
            SwitchListTile(value: st.allowPrescreen,
              title: const Text('Let AI pre-screen match suggestions'),
              onChanged: (v) => set(() => api.updateAgentSettings(allowPrescreen: v))),
            SwitchListTile(value: st.allowRooms,
              title: const Text('Let my agent take part in agent rooms'),
              onChanged: (v) => set(() => api.updateAgentSettings(allowRooms: v))),
          ]);
        }));
  }
}

/// Kinds shown on the phone; the server also accepts finer kinds and `*`.
const _prefKinds = {
  '*': 'Everything (default)',
  'chat': 'Chat messages',
  'request': 'Requests and interviews',
  'feed': 'Feed (likes, replies, follows)',
  'group': 'Groups',
};

class NotificationPrefsScreen extends StatelessWidget {
  const NotificationPrefsScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final api = AgoraScope.of(context).agora;
    return Scaffold(
      appBar: AppBar(title: const Text('Notifications')),
      body: AgoraLoader<NotificationPrefs>(
        load: api.notificationPrefs,
        builder: (context, prefs, reload) {
          Future<void> save(Future<void> Function() call) async {
            try {
              await call();
            } catch (e) {
              if (context.mounted) showAgoraSnack(context, 'Failed: $e');
            }
            await reload();
          }
          return ListView(children: [
            for (final e in _prefKinds.entries) ...[
              ListTile(title: Text(e.value)),
              SwitchListTile(key: Key('push-${e.key}'), dense: true, title: const Text('Push'),
                value: prefs.kind(e.key).push,
                onChanged: (v) => save(() => api.updateNotificationPrefs(
                  kinds: {e.key: prefs.kind(e.key).copyWith(push: v)}))),
              SwitchListTile(dense: true, title: const Text('In the app'),
                value: prefs.kind(e.key).inApp,
                onChanged: (v) => save(() => api.updateNotificationPrefs(
                  kinds: {e.key: prefs.kind(e.key).copyWith(inApp: v)}))),
            ],
            const Divider(),
            SwitchListTile(value: prefs.pushIncludeBody,
              title: const Text('Show message text in push notifications'),
              subtitle: const Text('Off: only a title is sent through Apple/Google'),
              onChanged: (v) => save(() => api.updateNotificationPrefs(pushIncludeBody: v))),
            ListTile(title: const Text('Quiet hours'),
              subtitle: Text(prefs.quietStart == null ? 'Off'
                : '${prefs.quietStart} to ${prefs.quietEnd}'),
              trailing: prefs.quietStart == null
                ? TextButton(child: const Text('22:00 to 07:00'), onPressed: () => save(() =>
                    api.updateNotificationPrefs(quietStart: '22:00', quietEnd: '07:00')))
                : TextButton(child: const Text('Turn off'), onPressed: () => save(() =>
                    api.updateNotificationPrefs(clearQuiet: true)))),
          ]);
        }));
  }
}
