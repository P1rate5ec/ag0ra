import 'package:material_ui/material_ui.dart';

import '../screens/profile.dart' show ReportDialog;
import '../services.dart';
import 'loader.dart';

/// Asks for a reason and files `POST /v1/moderation/reports`.
/// [kind] is one of `reportKinds` (moderation/router.py ReportIn).
Future<void> reportContent(BuildContext context, {required String kind,
    required String targetId, String? targetUserId}) async {
  final api = AgoraScope.of(context).agora;
  final r = await showDialog<(String, String)>(context: context,
    builder: (_) => const ReportDialog());
  if (r == null || !context.mounted) return;
  try {
    await api.report(kind: kind, targetId: targetId, targetUserId: targetUserId,
      reason: r.$1, details: r.$2);
    if (context.mounted) showAgoraSnack(context, 'Report sent to moderators');
  } catch (e) {
    if (context.mounted) showAgoraSnack(context, 'Failed: $e');
  }
}

/// Confirms, then runs [block]. Used for Agora users and Mastodon authors.
Future<void> confirmBlock(BuildContext context, String name,
    Future<void> Function() block) async {
  final ok = await showDialog<bool>(context: context, builder: (c) => AlertDialog(
    title: Text('Block $name?'),
    content: const Text('They will not be able to contact you or see your profile, '
      'and you will not see their posts.'),
    actions: [
      TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
      FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Block')),
    ]));
  if (ok != true || !context.mounted) return;
  try {
    await block();
    if (context.mounted) showAgoraSnack(context, 'Blocked');
  } catch (e) {
    if (context.mounted) showAgoraSnack(context, 'Failed: $e');
  }
}

/// Overflow menu with Report and Block, for every post and profile.
class SafetyMenu extends StatelessWidget {
  const SafetyMenu({super.key, required this.name, required this.onReport, required this.onBlock});

  final String name;
  final VoidCallback onReport;
  final VoidCallback onBlock;

  @override
  Widget build(BuildContext context) => PopupMenuButton<String>(
    tooltip: 'More',
    onSelected: (v) => v == 'report' ? onReport() : onBlock(),
    itemBuilder: (_) => [
      const PopupMenuItem(value: 'report', child: Text('Report')),
      PopupMenuItem(value: 'block', child: Text('Block $name')),
    ]);
}
