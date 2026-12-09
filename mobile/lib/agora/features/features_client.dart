/// Typed clients for the phone-first locked features, matched to
/// `services/agora/modules/{overmyshoulder,secondopinion,missingpiece,matching,assists,frontdesk,coldread,vault}/router.py`
/// as read on 2026-12-05. Workspaces and payments are view-only on mobile
/// (purchases happen on the web by design), so no payment calls live here.
library;

import '../api/json_http.dart';

// ---------------------------------------------------------------- models

/// Over My Shoulder help request (`overmyshoulder/api.py request_view`).
class HelpRequest {
  const HelpRequest({required this.id, this.state = '', this.instrument = '', this.problem = '',
    this.urgency = 'normal', this.youAreHelper = false, this.pingStatus, this.notices = const []});

  factory HelpRequest.fromJson(Json j) => HelpRequest(
    id: str(j['id']), state: str(j['state']), instrument: str(j['instrument']),
    problem: str(j['problem']), urgency: str(j['urgency'], 'normal'),
    youAreHelper: boolean(j['you_are_helper']), pingStatus: strOrNull(j['ping_status']),
    notices: j['notices'] is List ? strList(j['notices'])
      : [for (final v in obj(j['notices']).values) '$v']);

  final String id;
  final String state;
  final String instrument;
  final String problem;
  final String urgency;
  final bool youAreHelper;
  final String? pingStatus;
  final List<String> notices;
}

/// `GET /overmyshoulder/requests/{id}/session` (jitsi.py room_for).
class VideoSession {
  const VideoSession({required this.url, this.room = '', this.cameraHint = 'rear',
    this.recordingAllowed = false});

  factory VideoSession.fromJson(Json j) => VideoSession(url: str(j['url']), room: str(j['room']),
    cameraHint: str(j['camera_hint'], 'rear'), recordingAllowed: boolean(j['recording_allowed']));

  final String url;
  final String room;
  final String cameraHint;
  final bool recordingAllowed;
}

/// Missing Piece inbox row (`missingpiece/service.py inbox`).
class MissingPiecePing {
  const MissingPiecePing({required this.requestId, required this.title, this.description = '',
    this.skills = const [], this.why = '', this.myStatus = ''});

  factory MissingPiecePing.fromJson(Json j) => MissingPiecePing(
    requestId: str(j['id']), title: str(j['title']), description: str(j['description']),
    skills: strList(j['skills']), why: j['why'] is String ? j['why'] as String : '',
    myStatus: str(j['my_status']));

  final String requestId;
  final String title;
  final String description;
  final List<String> skills;
  final String why;
  final String myStatus;
}

/// `GET /matching/collision/current`.
class Collision {
  const Collision({required this.optedIn, this.userId, this.displayName, this.bridge, this.week});

  factory Collision.fromJson(Json j) {
    final c = j['collision'] is Map ? obj(j['collision']) : null;
    final bridge = c?['bridge'];
    return Collision(optedIn: boolean(j['opted_in']), userId: strOrNull(c?['user_id']),
      displayName: strOrNull(c?['display_name']), week: strOrNull(c?['week']),
      bridge: bridge == null ? null : bridge is String ? bridge
        : bridge is Map ? str(bridge['text'] ?? bridge['summary'] ?? bridge.values.join(' · '))
        : '$bridge');
  }

  final bool optedIn;
  final String? userId;
  final String? displayName;
  final String? bridge;
  final String? week;
}

/// `GET /assists/user/{id}` summary.
class AssistSummary {
  const AssistSummary({this.count = 0, this.byKind = const {}});

  factory AssistSummary.fromJson(Json j) => AssistSummary(count: integer(j['count']),
    byKind: {for (final e in obj(j['by_kind']).entries) e.key: integer(e.value)});

  final int count;
  final Map<String, int> byKind;
}

/// Front Desk question as staff see it (`frontdesk/queue.py staff_question_view`).
class DeskQuestion {
  const DeskQuestion({required this.id, required this.text, this.status = '', this.answer});

  factory DeskQuestion.fromJson(Json j) => DeskQuestion(id: str(j['id']), text: str(j['text']),
    status: str(j['status']), answer: strOrNull(j['answer']));

  final String id;
  final String text;
  final String status;
  final String? answer;

  /// Questions waiting for the author (queue.author_answer accepts these).
  bool get waitingForAuthor => status == 'escalated' || status == 'dismissed';
}

class Desk {
  const Desk({required this.id, this.title = '', this.waiting = 0});

  factory Desk.fromJson(Json j) => Desk(id: str(j['id']),
    title: str(j['title'] ?? j['name'] ?? j['slug']), waiting: integer(j['waiting']));

  final String id;
  final String title;
  final int waiting;
}

/// Cold Read opened for reading (`coldread/service.py open_read`).
class ColdReadOpen {
  const ColdReadOpen({required this.assignmentId, this.title = '', this.text = '',
    this.windowSeconds = 60, this.notice = ''});

  factory ColdReadOpen.fromJson(Json j) => ColdReadOpen(assignmentId: str(j['assignment_id']),
    title: str(j['title']), text: str(j['text']),
    windowSeconds: j['window_seconds'] == null ? 60 : integer(j['window_seconds']),
    notice: str(j['notice']));

  final String assignmentId;
  final String title;
  final String text;
  final int windowSeconds;
  final String notice;
}

/// Second Opinion inbox row (teaser until claimed).
class SecondOpinionItem {
  const SecondOpinionItem({required this.id, this.state = '', this.teaser = '', this.question,
    this.confidential = true});

  factory SecondOpinionItem.fromJson(Json j) => SecondOpinionItem(id: str(j['id']),
    state: str(j['state']), teaser: str(j['teaser']), question: strOrNull(j['question']),
    confidential: j['confidential'] != false);

  final String id;
  final String state;
  final String teaser;
  final String? question;
  final bool confidential;
}

/// Vault entry without content (`vault/service.py entry_dict`).
class VaultEntry {
  const VaultEntry({required this.id, this.kind = 'idea', this.sha256 = '', this.timestamp,
    this.encryptedMeta, this.ciphertext, this.nonce, this.ownerWrappedKey});

  factory VaultEntry.fromJson(Json j) => VaultEntry(id: str(j['id']), kind: str(j['kind'], 'idea'),
    sha256: str(j['sha256']), timestamp: strOrNull(j['timestamp']),
    encryptedMeta: j['encrypted_meta'] is Map ? obj(j['encrypted_meta']) : null,
    ciphertext: strOrNull(j['ciphertext']), nonce: strOrNull(j['nonce']),
    ownerWrappedKey: j['owner_wrapped_key'] is Map ? obj(j['owner_wrapped_key']) : null);

  final String id;
  final String kind;
  final String sha256;
  final String? timestamp;
  final Json? encryptedMeta;
  final String? ciphertext;
  final String? nonce;
  final Json? ownerWrappedKey;
}

// ---------------------------------------------------------------- client

class FeaturesClient {
  FeaturesClient(this.http);

  final JsonHttp http;
  static const _v = '/v1';

  // Which features are on (GET /v1/features) lives in launch_features.dart (LaunchFeatures), the one client.

  // Over My Shoulder
  Future<HelpRequest> requestHelp({required String instrument, required String problem,
      String urgency = 'normal'}) async =>
    HelpRequest.fromJson(obj(await http.post('$_v/overmyshoulder/requests',
      body: {'instrument': instrument, 'problem': problem, 'urgency': urgency})));

  Future<List<HelpRequest>> myHelpRequests() async =>
    [for (final r in objList(await http.get('$_v/overmyshoulder/requests/mine'))) HelpRequest.fromJson(r)];

  Future<List<HelpRequest>> helpPings() async =>
    [for (final r in objList(await http.get('$_v/overmyshoulder/pings'))) HelpRequest.fromJson(r)];

  /// 0 turns on-call off; the server caps it (4 h).
  Future<void> setOnCall(int minutes) =>
    http.post('$_v/overmyshoulder/helper/on-call', body: {'minutes': minutes});

  Future<VideoSession> acceptHelp(String id) async =>
    VideoSession.fromJson(obj(obj(await http.post('$_v/overmyshoulder/requests/$id/accept'))['session']));

  Future<void> declineHelp(String id) => http.post('$_v/overmyshoulder/requests/$id/decline');

  Future<VideoSession> helpSession(String id) async =>
    VideoSession.fromJson(obj(await http.get('$_v/overmyshoulder/requests/$id/session')));

  // Second Opinion
  Future<String> askSecondOpinion(String question, {String contextKind = 'other',
      String? contextId, String? groupId}) async =>
    str(obj(await http.post('$_v/secondopinion/escalations', body: {
      'question': question, 'context_kind': contextKind,
      'context_id': ?contextId, 'group_id': ?groupId}))['id']);

  Future<List<SecondOpinionItem>> secondOpinionInbox() async =>
    [for (final r in objList(await http.get('$_v/secondopinion/inbox'))) SecondOpinionItem.fromJson(r)];

  // Missing Piece
  Future<List<MissingPiecePing>> missingPieceInbox() async =>
    [for (final r in objList(await http.get('$_v/missingpiece/inbox'))) MissingPiecePing.fromJson(r)];

  /// [response] is `help` or `decline`.
  Future<String> respondMissingPiece(String requestId, String response, {String note = ''}) async =>
    str(obj(await http.post('$_v/missingpiece/requests/$requestId/respond',
      body: {'response': response, 'note': note}))['status']);

  // Collision of the Week
  Future<Collision> collision() async =>
    Collision.fromJson(obj(await http.get('$_v/matching/collision/current')));

  Future<void> setCollisionOptIn(bool on) =>
    http.post('$_v/matching/collision/${on ? 'opt-in' : 'opt-out'}');

  // Assists
  Future<AssistSummary> assistsFor(String userId) async =>
    AssistSummary.fromJson(obj(await http.get('$_v/assists/user/${Uri.encodeComponent(userId)}')));

  // Front Desk (author answers from the phone)
  Future<List<Desk>> myDesks() async =>
    [for (final d in objList(await http.get('$_v/frontdesk/desks/mine'))) Desk.fromJson(d)];

  Future<List<DeskQuestion>> deskQuestions(String deskId, {String? status}) async =>
    [for (final q in objList(await http.get('$_v/frontdesk/desks/$deskId/questions',
      query: {'status': status}))) DeskQuestion.fromJson(q)];

  Future<void> answerDeskQuestion(String deskId, String qid, String text,
      {bool saveAsNote = false, bool publish = false}) =>
    http.post('$_v/frontdesk/desks/$deskId/questions/$qid/answer',
      body: {'text': text, 'save_as_note': saveAsNote, 'publish': publish});

  // Cold Read
  Future<List<Json>> coldReadInvitations() async => objList(await http.get('$_v/coldread/invitations'));

  Future<ColdReadOpen> openColdRead(String assignmentId) async =>
    ColdReadOpen.fromJson(obj(await http.post('$_v/coldread/reads/$assignmentId/open',
      body: {'ack_confidentiality': true})));

  Future<void> answerColdRead(String assignmentId, {required String about,
      required String found, required String matters, required String confused}) =>
    http.post('$_v/coldread/reads/$assignmentId/answer',
      body: {'about': about, 'found': found, 'matters': matters, 'confused': confused});

  // Idea Vault (ciphertext only; see vault/vault_crypto.dart)
  /// `PUT /vault/keys/me`. Replacing an existing key needs [expectedFingerprint]
  /// (the fingerprint of the key being replaced; 409 `key_exists` otherwise,
  /// with `current_fingerprint`) and a recent sign-in (401 `reauth_required`).
  Future<void> putVaultKey(String publicKeyB64, {String? expectedFingerprint}) =>
    http.put('$_v/vault/keys/me', body: {'public_key': publicKeyB64,
      'expected_fingerprint': ?expectedFingerprint});

  Future<VaultEntry> createVaultEntry(Map<String, Object?> body) async =>
    VaultEntry.fromJson(obj(await http.post('$_v/vault/entries', body: body)));

  Future<List<VaultEntry>> vaultEntries() async =>
    [for (final e in objList(await http.get('$_v/vault/entries'))) VaultEntry.fromJson(e)];

  Future<VaultEntry> vaultEntry(String id) async =>
    VaultEntry.fromJson(obj(await http.get('$_v/vault/entries/$id')));
}
