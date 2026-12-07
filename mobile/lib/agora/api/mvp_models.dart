/// Typed models for MVP screens added in wave 2 (requests interviews,
/// groups, assistant, moderation policy, settings), matched to
/// `services/agora/modules/{requests,groups,bots,agents,moderation,notifications}/router.py`
/// as read on 2026-12-05.
library;

import 'json_http.dart';

/// `_iv()` in requests/router.py: the interview opened on accept.
class Interview {
  const Interview({required this.id, this.kind = 'pair', this.conversationId,
    this.jitsiUrl, this.rateDueAt, this.groupId, this.status = ''});

  factory Interview.fromJson(Json j) => Interview(
    id: str(j['id']), kind: str(j['kind'], 'pair'),
    conversationId: strOrNull(j['conversation_id']), jitsiUrl: strOrNull(j['jitsi_url']),
    rateDueAt: date(j['rate_due_at']), groupId: strOrNull(j['group_id']),
    status: str(j['status']));

  final String id;
  final String kind;

  /// Zulip conversation (DM) id opened by the bridge bot.
  final String? conversationId;
  final String? jitsiUrl;
  final DateTime? rateDueAt;
  final String? groupId;
  final String status;
}

/// `POST /v1/requests/{id}/accept` -> `{request, interview}`.
class AcceptResult {
  const AcceptResult({required this.requestId, required this.interview});

  factory AcceptResult.fromJson(Json j) => AcceptResult(
    requestId: str(obj(j['request'])['id']),
    interview: Interview.fromJson(obj(j['interview'])));

  final String requestId;
  final Interview interview;
}

/// `GET /v1/groups/{id}/members` row.
class GroupMember {
  const GroupMember({required this.userId, this.displayName = '', this.role = 'member',
    this.isAgent = false});

  factory GroupMember.fromJson(Json j) => GroupMember(
    userId: str(j['user_id']), displayName: str(j['display_name']),
    role: str(j['role'], 'member'), isAgent: boolean(j['is_agent']));

  final String userId;
  final String displayName;
  final String role;
  final bool isAgent;
}

/// Group AI policies (groups/service.py AI_POLICIES).
const groupAiPolicies = {
  'humans_only': 'Humans only (no AI agents)',
  'read': 'AI may read, not post',
  'post': 'AI may read and post',
};

/// `GET /v1/bots/groups/{group_id}` row (bots/service.py public_view + config).
class GroupBot {
  const GroupBot({required this.id, required this.name, this.handle = '',
    this.description = '', this.kind = '', this.label = '', this.commands = const []});

  factory GroupBot.fromJson(Json j) => GroupBot(
    id: str(j['id']), name: str(j['name']), handle: str(j['handle']),
    description: str(j['description']), kind: str(j['kind']), label: str(j['label']),
    commands: [for (final c in (j['commands'] is List ? j['commands'] as List : const []))
      c is Map ? str(c['name'] ?? c['command']) : '$c']);

  final String id;
  final String name;
  final String handle;
  final String description;
  final String kind;

  /// Server-provided label, e.g. "Third-party bot (not run by Agora)".
  final String label;
  final List<String> commands;
}

/// `POST /v1/agents/groups/{id}/ask` -> `{answer, label, delivered}`.
class AssistantAnswer {
  const AssistantAnswer({required this.answer, this.label = 'AI', this.delivered = 'response'});

  factory AssistantAnswer.fromJson(Json j) => AssistantAnswer(
    answer: str(j['answer']), label: str(j['label'], 'AI'),
    delivered: str(j['delivered'], 'response'));

  final String answer;

  /// Always shown next to the answer: AI output is labelled.
  final String label;
  final String delivered;
}

/// `GET /v1/moderation/policy` (no auth needed).
class ModerationPolicy {
  const ModerationPolicy({this.minimumAge = 18, this.summary = const [],
    this.contactEmail = '', this.reportResponse = ''});

  factory ModerationPolicy.fromJson(Json j) => ModerationPolicy(
    minimumAge: j['minimum_age'] == null ? 13 : integer(j['minimum_age']),
    summary: strList(j['summary']), contactEmail: str(j['contact_email']),
    reportResponse: str(j['report_response']));

  final int minimumAge;
  final List<String> summary;
  final String contactEmail;
  final String reportResponse;
}

/// Report reasons accepted by moderation/router.py ReportIn.
const reportReasonLabels = {
  'spam': 'Spam', 'harassment': 'Harassment', 'hate': 'Hate', 'sexual': 'Sexual content',
  'violence': 'Violence', 'self_harm': 'Self-harm', 'impersonation': 'Impersonation',
  'scam': 'Scam', 'minor': 'Involves a minor', 'other': 'Other',
};

/// Report target kinds accepted by ReportIn.
const reportKinds = {'user', 'chat_message', 'feed_status', 'profile', 'group', 'agent', 'other'};

/// `GET|PUT /v1/agents/settings` (the parts the phone edits).
class AgentSettings {
  const AgentSettings({this.aiOptIn = false, this.allowPrescreen = false, this.allowRooms = false});

  factory AgentSettings.fromJson(Json j) => AgentSettings(
    aiOptIn: boolean(j['ai_opt_in']), allowPrescreen: boolean(j['allow_prescreen']),
    allowRooms: boolean(j['allow_rooms']));

  final bool aiOptIn;
  final bool allowPrescreen;
  final bool allowRooms;
}

/// One kind's channels in notification preferences.
class KindPrefs {
  const KindPrefs({this.inApp = true, this.push = true, this.emailDigest = false});

  factory KindPrefs.fromJson(Json j) => KindPrefs(
    inApp: j['in_app'] != false, push: j['push'] != false, emailDigest: boolean(j['email_digest']));

  final bool inApp;
  final bool push;
  final bool emailDigest;

  Json toJson() => {'in_app': inApp, 'push': push, 'email_digest': emailDigest};

  KindPrefs copyWith({bool? inApp, bool? push, bool? emailDigest}) => KindPrefs(
    inApp: inApp ?? this.inApp, push: push ?? this.push, emailDigest: emailDigest ?? this.emailDigest);
}

/// `GET|PUT /v1/notifications/preferences`.
class NotificationPrefs {
  const NotificationPrefs({this.kinds = const {}, this.quietStart, this.quietEnd,
    this.timezone, this.pushIncludeBody = false});

  factory NotificationPrefs.fromJson(Json j) => NotificationPrefs(
    kinds: {for (final e in obj(j['kinds']).entries) e.key: KindPrefs.fromJson(obj(e.value))},
    quietStart: strOrNull(j['quiet_start']), quietEnd: strOrNull(j['quiet_end']),
    timezone: strOrNull(j['timezone']), pushIncludeBody: boolean(j['push_include_body']));

  final Map<String, KindPrefs> kinds;
  final String? quietStart;
  final String? quietEnd;
  final String? timezone;
  final bool pushIncludeBody;

  KindPrefs kind(String k) => kinds[k] ?? kinds['*'] ?? const KindPrefs();
}

/// Profile fields with per-field visibility (profile/service.py CONTENT_FIELDS).
const profileContentFields = [
  'display_name', 'bio', 'fields', 'methods', 'topics', 'career_stage', 'goals',
  'languages', 'timezone', 'open_questions', 'availability', 'links',
];

/// Visibility levels (profile/schemas.py Level).
const visibilityLevels = ['public', 'followers', 'matches', 'private'];
