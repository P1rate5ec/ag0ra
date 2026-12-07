/// Typed models for the Agora API (`services/agora/modules/*/router.py`).
///
/// Field names follow the routers as read on 2026-12-05; readers are tolerant
/// of missing keys because the backend is being written in parallel.
library;

import 'json_http.dart';

/// `GET /v1/account/me`
class AgoraAccount {
  const AgoraAccount({
    required this.userId,
    required this.displayName,
    this.email,
    this.orcid,
    this.status = 'active',
    this.adultConfirmed = false,
    this.ageChecked = false,
    this.isAgent = false,
    this.zulipUserId,
    this.mastodonAccountId,
    this.provisioning = const {},
  });

  factory AgoraAccount.fromJson(Json j) => AgoraAccount(
    userId: str(j['user_id']),
    displayName: str(j['display_name']),
    email: strOrNull(j['email']),
    orcid: strOrNull(j['orcid']),
    status: str(j['status'], 'active'),
    adultConfirmed: boolean(j['adult_confirmed']),
    ageChecked: boolean(j['age_checked']) || boolean(j['adult_confirmed']),
    isAgent: boolean(j['is_agent']),
    zulipUserId: strOrNull(j['zulip_user_id']),
    mastodonAccountId: strOrNull(j['mastodon_account_id']),
    provisioning: {
      for (final e in obj(j['provisioning']).entries) e.key: str(e.value)},
  );

  final String userId;
  final String displayName;
  final String? email;
  final String? orcid;
  final String status;
  /// 18 or older: may use paid, payment, escrow and contract features.
  final bool adultConfirmed;
  /// Passed the one-time sign-up age check.
  final bool ageChecked;
  final bool isAgent;
  final String? zulipUserId;
  final String? mastodonAccountId;
  final Map<String, String> provisioning;
}

/// One onboarding step from `GET /v1/profile/onboarding`.
class OnboardingStep {
  const OnboardingStep({required this.step, this.complete = false,
    this.skipped = false, this.optional = false});

  factory OnboardingStep.fromJson(Json j) => OnboardingStep(
    step: str(j['step']), complete: boolean(j['complete']),
    skipped: boolean(j['skipped']), optional: boolean(j['optional']));

  final String step;
  final bool complete;
  final bool skipped;
  final bool optional;
}

class OnboardingState {
  const OnboardingState({this.steps = const [], this.nextStep,
    this.completed = false, this.completeness = 0});

  factory OnboardingState.fromJson(Json j) => OnboardingState(
    steps: [for (final s in objList(j['steps'])) OnboardingStep.fromJson(s)],
    nextStep: strOrNull(j['next_step']),
    completed: boolean(j['completed']),
    completeness: number(j['completeness']));

  /// Step order as defined in profile/service.py STEPS.
  static const allSteps = ['basics', 'research', 'goals', 'open', 'links'];

  final List<OnboardingStep> steps;
  final String? nextStep;
  final bool completed;
  final double completeness;
}

/// A research profile (own full view or another user's visible view).
class AgoraProfile {
  const AgoraProfile({
    required this.userId,
    this.displayName = '',
    this.bio = '',
    this.fields = const [],
    this.methods = const [],
    this.topics = const [],
    this.careerStage,
    this.goals = const [],
    this.languages = const [],
    this.timezone,
    this.openQuestions = const [],
    this.availability,
    this.links = const {},
    this.visibility = const {},
    this.onboarding,
  });

  factory AgoraProfile.fromJson(Json j) => AgoraProfile(
    userId: str(j['user_id']),
    displayName: str(j['display_name']),
    bio: str(j['bio']),
    fields: strList(j['fields']),
    methods: strList(j['methods']),
    topics: strList(j['topics']),
    careerStage: strOrNull(j['career_stage']),
    goals: strList(j['goals']),
    languages: strList(j['languages']),
    timezone: strOrNull(j['timezone']),
    openQuestions: strList(j['open_questions']),
    availability: strOrNull(j['availability']),
    links: {for (final e in obj(j['links']).entries) e.key: str(e.value)},
    visibility: {for (final e in obj(j['visibility']).entries) e.key: str(e.value)},
    onboarding: j['onboarding'] is Map
      ? OnboardingState.fromJson(obj(j['onboarding'])) : null,
  );

  final String userId;
  final String displayName;
  final String bio;
  final List<String> fields;
  final List<String> methods;
  final List<String> topics;
  final String? careerStage;
  final List<String> goals;
  final List<String> languages;
  final String? timezone;
  final List<String> openQuestions;
  final String? availability;
  final Map<String, String> links;

  /// Per-field level: public / followers / matches / private.
  final Map<String, String> visibility;
  final OnboardingState? onboarding;
}

/// Partial profile update for `PATCH /v1/profile/me` and onboarding steps.
/// Only non-null fields are sent.
class ProfileUpdate {
  const ProfileUpdate({this.displayName, this.bio, this.fields, this.methods,
    this.topics, this.careerStage, this.goals, this.languages, this.timezone,
    this.openQuestions, this.availability, this.links, this.visibility});

  final String? displayName;
  final String? bio;
  final List<String>? fields;
  final List<String>? methods;
  final List<String>? topics;
  final String? careerStage;
  final List<String>? goals;
  final List<String>? languages;
  final String? timezone;
  final List<String>? openQuestions;
  final String? availability;
  final Map<String, String>? links;
  final Map<String, String>? visibility;

  Json toJson() => {
    if (displayName != null) 'display_name': displayName,
    if (bio != null) 'bio': bio,
    if (fields != null) 'fields': fields,
    if (methods != null) 'methods': methods,
    if (topics != null) 'topics': topics,
    if (careerStage != null) 'career_stage': careerStage,
    if (goals != null) 'goals': goals,
    if (languages != null) 'languages': languages,
    if (timezone != null) 'timezone': timezone,
    if (openQuestions != null) 'open_questions': openQuestions,
    if (availability != null) 'availability': availability,
    if (links != null) 'links': links,
    if (visibility != null) 'visibility': visibility,
  };
}

/// A Discover card from `GET /v1/matching/suggestions`.
class MatchSuggestion {
  const MatchSuggestion({
    required this.userId,
    required this.displayName,
    this.score = 0,
    this.why = '',
    this.fields = const [],
    this.crossField = false,
    this.sharedMethods = const [],
    this.sharedTopics = const [],
  });

  factory MatchSuggestion.fromJson(Json j) => MatchSuggestion(
    userId: str(j['user_id']),
    displayName: str(j['display_name']),
    score: number(j['score']),
    why: str(j['why']),
    fields: strList(j['fields']),
    crossField: boolean(j['cross_field']),
    sharedMethods: strList(j['shared_methods']),
    sharedTopics: strList(j['shared_topics']),
  );

  final String userId;
  final String displayName;
  final double score;

  /// The "why you match" line.
  final String why;
  final List<String> fields;
  final bool crossField;
  final List<String> sharedMethods;
  final List<String> sharedTopics;
}

/// A connect request (`/v1/requests`).
class ConnectRequest {
  const ConnectRequest({required this.id, required this.fromUserId,
    required this.toUserId, this.note = '', this.status = 'pending',
    this.proposedTime, this.createdAt});

  factory ConnectRequest.fromJson(Json j) => ConnectRequest(
    id: str(j['id']),
    fromUserId: str(j['from_user_id']),
    toUserId: str(j['to_user_id']),
    note: str(j['note']),
    status: str(j['status'], 'pending'),
    proposedTime: date(j['proposed_time']),
    createdAt: date(j['created_at']),
  );

  final String id;
  final String fromUserId;
  final String toUserId;
  final String note;
  final String status;
  final DateTime? proposedTime;
  final DateTime? createdAt;
}

/// An in-app notification (`GET /v1/notifications`), already merged
/// server-side from Agora, Zulip and Mastodon where possible.
class AgoraNotification {
  const AgoraNotification({required this.id, required this.kind,
    this.title = '', this.body = '', this.data = const {},
    this.source = 'agora', this.read = false, this.createdAt});

  factory AgoraNotification.fromJson(Json j) => AgoraNotification(
    id: str(j['id']),
    kind: str(j['kind']),
    title: str(j['title']),
    body: str(j['body']),
    data: obj(j['data']),
    source: str(j['source'], 'agora'),
    read: boolean(j['read']),
    createdAt: date(j['created_at']),
  );

  final String id;
  final String kind;
  final String title;
  final String body;
  final Json data;

  /// agora / zulip / mastodon.
  final String source;
  final bool read;
  final DateTime? createdAt;
}

class NotificationPage {
  const NotificationPage({this.items = const [], this.unreadCount = 0, this.nextBefore});

  factory NotificationPage.fromJson(Json j) => NotificationPage(
    items: [for (final i in objList(j['items'])) AgoraNotification.fromJson(i)],
    unreadCount: integer(j['unread_count']),
    nextBefore: strOrNull(j['next_before']));

  final List<AgoraNotification> items;
  final int unreadCount;
  final String? nextBefore;
}

/// A study group (`/v1/groups`).
class AgoraGroup {
  const AgoraGroup({required this.id, required this.name, this.description = '',
    this.kind = 'study', this.aiPolicy = 'post', this.status = 'active',
    this.memberCount = 0, this.myRole, this.sizeNote});

  factory AgoraGroup.fromJson(Json j) => AgoraGroup(
    id: str(j['id']),
    name: str(j['name']),
    description: str(j['description']),
    kind: str(j['kind'], 'study'),
    aiPolicy: str(j['ai_policy'], 'post'),
    status: str(j['status'], 'active'),
    memberCount: integer(j['member_count']),
    myRole: strOrNull(j['my_role']),
    sizeNote: strOrNull(j['size_note']),
  );

  final String id;
  final String name;
  final String description;
  final String kind;
  final String aiPolicy;
  final String status;
  final int memberCount;
  final String? myRole;
  final String? sizeNote;
}

/// Report reasons accepted by `POST /v1/moderation/reports`.
const reportReasons = ['spam', 'harassment', 'hate', 'sexual', 'violence',
  'self_harm', 'impersonation', 'scam', 'minor', 'other'];

/// YYYY-MM-DD for a birth date (date only, no time zone).
String birthDateString(DateTime d) =>
  '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';
