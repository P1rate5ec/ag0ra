import 'agora_models.dart';
import 'feed_models.dart';
import 'json_http.dart';
import 'mvp_models.dart';

/// Client for our FastAPI services, mounted under `/v1`.
///
/// Routes mirror `services/agora/modules/<name>/router.py` as of 2026-12-05.
class AgoraClient {
  AgoraClient(this.http);

  final JsonHttp http;

  static const _v = '/v1';

  // ---- account ----------------------------------------------------------

  Future<AgoraAccount> me() async =>
    AgoraAccount.fromJson(obj(await http.get('$_v/account/me')));

  /// One-time sign-up age check. The server keeps only the outcome, never the date.
  Future<void> confirmAge(DateTime birthDate) =>
    http.post('$_v/account/confirm-age', body: {'birth_date': birthDateString(birthDate)});

  Future<Json> exportMyData() async => obj(await http.post('$_v/account/export'));

  Future<void> deleteAccount() => http.delete('$_v/account/me');

  /// Feed link status (`GET /v1/account/feed/link`): `{linked: bool, ...}`.
  Future<bool> feedLinked() async => boolean(obj(await http.get('$_v/account/feed/link'))['linked']);

  /// Starts connecting the member's feed; returns the address to open in the browser.
  Future<Uri> startFeedLink() async =>
    Uri.parse(str(obj(await http.post('$_v/account/feed/link'))['authorize_url']));

  // ---- security ---------------------------------------------------------

  /// Ends every session of this member on the server (security/router.py).
  Future<void> signOutEverywhere() => http.post('$_v/security/sign-out-everywhere');

  // ---- profile ----------------------------------------------------------

  Future<Map<String, List<String>>> taxonomy() async {
    final j = obj(await http.get('$_v/profile/taxonomy'));
    return {for (final e in j.entries) e.key: strList(e.value)};
  }

  Future<AgoraProfile> myProfile() async =>
    AgoraProfile.fromJson(obj(await http.get('$_v/profile/me')));

  Future<AgoraProfile> updateProfile(ProfileUpdate update) async =>
    AgoraProfile.fromJson(obj(await http.patch('$_v/profile/me', body: update.toJson())));

  Future<AgoraProfile> profileOf(String userId) async =>
    AgoraProfile.fromJson(obj(await http.get('$_v/profile/${Uri.encodeComponent(userId)}')));

  Future<OnboardingState> onboarding() async =>
    OnboardingState.fromJson(obj(await http.get('$_v/profile/onboarding')));

  /// Saves one onboarding step (`basics`, `research`, `goals`, `open`, `links`).
  Future<OnboardingState> saveOnboardingStep(String step, ProfileUpdate data,
      {bool skip = false}) async {
    final j = obj(await http.put('$_v/profile/onboarding',
      body: {'step': step, 'data': data.toJson(), 'skip': skip}));
    // profile/service.py save_step returns the onboarding state; a profile
    // wrapping it is accepted too in case that changes.
    return OnboardingState.fromJson(j['onboarding'] is Map ? obj(j['onboarding']) : j);
  }

  // ---- matching ---------------------------------------------------------

  Future<List<MatchSuggestion>> suggestions({int limit = 10}) async {
    final j = obj(await http.get('$_v/matching/suggestions', query: {'limit': limit}));
    return [for (final i in objList(j['items'])) MatchSuggestion.fromJson(i)];
  }

  Future<void> saveSuggestion(String userId) =>
    http.post('$_v/matching/suggestions/${Uri.encodeComponent(userId)}/save');

  Future<void> skipSuggestion(String userId) =>
    http.post('$_v/matching/suggestions/${Uri.encodeComponent(userId)}/skip');

  Future<List<MatchSuggestion>> saved() async {
    final j = obj(await http.get('$_v/matching/saved'));
    return [for (final i in objList(j['items'])) MatchSuggestion.fromJson(i)];
  }

  // ---- requests ---------------------------------------------------------

  Future<ConnectRequest> sendRequest(String toUserId,
      {String note = '', DateTime? proposedTime}) async =>
    ConnectRequest.fromJson(obj(await http.post('$_v/requests', body: {
      'to_user_id': toUserId,
      'note': note,
      if (proposedTime != null) 'proposed_time': proposedTime.toUtc().toIso8601String(),
    })));

  Future<List<ConnectRequest>> incomingRequests() async =>
    [for (final r in objList(await http.get('$_v/requests/incoming'))) ConnectRequest.fromJson(r)];

  Future<List<ConnectRequest>> outgoingRequests() async =>
    [for (final r in objList(await http.get('$_v/requests/outgoing'))) ConnectRequest.fromJson(r)];

  Future<List<String>> connections() async =>
    strList(await http.get('$_v/requests/connections'));

  /// Returns the interview (Zulip DM conversation id, Jitsi link, rating due date).
  /// The server takes no note on accept/decline (requests/router.py).
  Future<AcceptResult> acceptRequest(String id) async =>
    AcceptResult.fromJson(obj(await http.post('$_v/requests/$id/accept')));

  Future<void> declineRequest(String id) => http.post('$_v/requests/$id/decline');

  Future<void> withdrawRequest(String id) => http.post('$_v/requests/$id/withdraw');

  Future<void> rateInterview(String interviewId, {required bool goodFit, String note = ''}) =>
    http.post('$_v/requests/interviews/$interviewId/rate',
      body: {'good_fit': goodFit, 'note': note});

  Future<void> removeConnection(String userId) =>
    http.delete('$_v/requests/connections/${Uri.encodeComponent(userId)}');

  // ---- notifications ----------------------------------------------------

  Future<NotificationPage> notifications({bool unreadOnly = false, int limit = 30,
      String? before}) async =>
    NotificationPage.fromJson(obj(await http.get('$_v/notifications', query: {
      'unread_only': unreadOnly, 'limit': limit, 'before': before})));

  Future<int> unreadCount() async =>
    integer(obj(await http.get('$_v/notifications/unread-count'))['unread_count']);

  Future<void> markRead(String id) => http.post('$_v/notifications/$id/read');

  Future<void> markAllRead() => http.post('$_v/notifications/read-all');

  /// Registers this device for Agora push. `platform` is `ios` or `android`.
  /// TODO(reconcile): needs our own FCM/APNs keys (docs/NEEDS_HUMAN.md).
  Future<void> registerDevice({required String platform, required String token,
      String appVersion = ''}) =>
    http.post('$_v/notifications/devices',
      body: {'platform': platform, 'token': token, 'app_version': appVersion});

  Future<void> unregisterDevice(String token) =>
    http.delete('$_v/notifications/devices', query: {'token': token});

  Future<NotificationPrefs> notificationPrefs() async =>
    NotificationPrefs.fromJson(obj(await http.get('$_v/notifications/preferences')));

  /// `kinds` maps a kind or prefix (`chat`, `feed`, `*`) to its channels.
  Future<NotificationPrefs> updateNotificationPrefs({Map<String, KindPrefs>? kinds,
      String? quietStart, String? quietEnd, bool clearQuiet = false, bool? pushIncludeBody}) async =>
    NotificationPrefs.fromJson(obj(await http.put('$_v/notifications/preferences', body: {
      if (kinds != null) 'kinds': {for (final e in kinds.entries) e.key: e.value.toJson()},
      'quiet_start': ?quietStart, 'quiet_end': ?quietEnd,
      'clear_quiet': clearQuiet, 'push_include_body': ?pushIncludeBody,
    })));

  // ---- groups -----------------------------------------------------------

  Future<List<AgoraGroup>> myGroups() async =>
    [for (final g in objList(await http.get('$_v/groups'))) AgoraGroup.fromJson(g)];

  Future<AgoraGroup> group(String id) async =>
    AgoraGroup.fromJson(obj(await http.get('$_v/groups/$id')));

  Future<AgoraGroup> createGroup({required String name, String description = '',
      String kind = 'study', List<String> memberIds = const []}) async =>
    AgoraGroup.fromJson(obj(await http.post('$_v/groups', body: {
      'name': name, 'description': description, 'kind': kind, 'member_ids': memberIds})));

  Future<List<GroupMember>> groupMembers(String id) async =>
    [for (final m in objList(await http.get('$_v/groups/$id/members'))) GroupMember.fromJson(m)];

  /// Admins only. `policy` is one of [groupAiPolicies].
  Future<void> setGroupAiPolicy(String id, String policy) =>
    http.put('$_v/groups/$id/ai-policy', body: {'ai_policy': policy});

  Future<List<GroupBot>> groupBots(String groupId) async =>
    [for (final b in objList(await http.get('$_v/bots/groups/$groupId'))) GroupBot.fromJson(b)];

  /// `POST /bots/{id}/dm`: Agora opens (or returns) a DM of me + the bot + its bridge bot (members cannot start
  /// DMs in the chat engine). Returns the conversation id (`dm:<ids>`); the DM then shows up in Chats.
  Future<String> openBotDm(String botId) async =>
    str(obj(await http.post('$_v/bots/${Uri.encodeComponent(botId)}/dm'))['conversation_id']);

  /// Group assistant (agents/router.py `POST /agents/groups/{id}/ask`).
  /// Answer goes only to the caller unless [post] is true.
  Future<AssistantAnswer> askGroupAssistant(String groupId, String text,
      {String? topic, bool post = false}) async =>
    AssistantAnswer.fromJson(obj(await http.post('$_v/agents/groups/$groupId/ask',
      body: {'text': text, 'topic': ?topic, 'post': post})));

  /// "summarize" is a built-in assistant command (agents/assistant.py).
  Future<AssistantAnswer> summariseGroup(String groupId, {String? topic}) =>
    askGroupAssistant(groupId, 'summarize', topic: topic);

  Future<void> leaveGroup(String id) => http.post('$_v/groups/$id/leave');

  Future<List<Json>> myGroupInvites() async => objList(await http.get('$_v/groups/invites/mine'));

  Future<void> acceptGroupInvite(String inviteId) =>
    http.post('$_v/groups/invites/$inviteId/accept');

  Future<void> declineGroupInvite(String inviteId) =>
    http.post('$_v/groups/invites/$inviteId/decline');

  // ---- moderation (block / report on every profile) -----------------------

  Future<void> block(String userId) =>
    http.post('$_v/moderation/blocks/${Uri.encodeComponent(userId)}');

  Future<void> unblock(String userId) =>
    http.delete('$_v/moderation/blocks/${Uri.encodeComponent(userId)}');

  Future<List<String>> myBlocks() async {
    final j = await http.get('$_v/moderation/blocks');
    if (j is List) return [for (final b in j) b is Map ? str(b['blocked_id'] ?? b['user_id']) : '$b'];
    return strList(obj(j)['items']);
  }

  Future<ModerationPolicy> moderationPolicy() async =>
    ModerationPolicy.fromJson(obj(await http.get('$_v/moderation/policy')));

  Future<void> report({required String kind, required String targetId,
      required String reason, String details = '', String? targetUserId}) =>
    http.post('$_v/moderation/reports', body: {
      'kind': kind, 'target_id': targetId, 'reason': reason, 'details': details,
      'target_user_id': ?targetUserId,
    });

  // ---- AI settings ----------------------------------------------------

  Future<AgentSettings> agentSettings() async =>
    AgentSettings.fromJson(obj(await http.get('$_v/agents/settings')));

  Future<AgentSettings> updateAgentSettings({bool? aiOptIn, bool? allowPrescreen,
      bool? allowRooms}) async =>
    AgentSettings.fromJson(obj(await http.put('$_v/agents/settings', body: {
      'ai_opt_in': ?aiOptIn, 'allow_prescreen': ?allowPrescreen, 'allow_rooms': ?allowRooms})));

  /// Per-field visibility (`PATCH /profile/me {visibility: {field: level}}`).
  Future<void> setVisibility(Map<String, String> visibility) =>
    http.patch('$_v/profile/me', body: {'visibility': visibility});

  // ---- feed (our API; the phone reads the feed only through it, audit N18) --

  /// Home timeline, filtered by Agora's safety rules for this viewer (feed/router.py).
  Future<FeedTimeline> homeFeed({int limit = 40, String? maxId}) async =>
    FeedTimeline.fromJson(await http.get('$_v/feed/home', query: {'limit': limit, 'max_id': maxId}));

  /// New post through Agora's text check (`POST /v1/feed/posts`).
  Future<void> createFeedPost(String text, {String visibility = 'public'}) =>
    http.post('$_v/feed/posts', body: {'text': text, 'visibility': visibility});

  // ---- feed helpers (our API, beside Mastodon) ----------------------------

  /// Follow a matched person on Mastodon in one tap, via our feed module.
  Future<void> followOnFeed(String userId) => http.post('$_v/feed/follow/$userId');

  /// Opens a Zulip group to discuss a feed post. Returns the server's payload.
  Future<Json> discussPost(String statusId) async =>
    obj(await http.post('$_v/feed/posts/$statusId/discuss'));
}
