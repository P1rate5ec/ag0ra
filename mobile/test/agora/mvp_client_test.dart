import 'package:checks/checks.dart';
import 'package:test/test.dart';
import 'package:zulip/agora/api/agora_client.dart';
import 'package:zulip/agora/api/mvp_models.dart';

import 'fake_http.dart';

void main() {
  late FakeBackend fake;
  late AgoraClient api;

  setUp(() {
    fake = FakeBackend();
    api = fake.services().agora;
  });

  test('accept returns the interview with Zulip conversation and Jitsi link', () async {
    fake.on('POST /v1/requests/r1/accept', {
      'request': {'id': 'r1', 'status': 'accepted'},
      'interview': {'id': 'iv1', 'kind': 'pair', 'conversation_id': 'dm-9',
        'jitsi_url': 'https://meet.test/agora-iv1', 'rate_due_at': '2026-12-08T10:00:00Z',
        'status': 'open'}});
    final r = await api.acceptRequest('r1');
    check(r.requestId).equals('r1');
    check(r.interview.conversationId).equals('dm-9');
    check(r.interview.jitsiUrl).equals('https://meet.test/agora-iv1');
    check(r.interview.rateDueAt!.toUtc().day).equals(8);
  });

  test('group members, bots, AI policy', () async {
    fake
      ..on('GET /v1/groups/g1/members', [{'user_id': 'u1', 'display_name': 'A', 'role': 'admin', 'is_agent': false},
        {'user_id': 'b1', 'display_name': 'Helper', 'role': 'member', 'is_agent': true}])
      ..on('GET /v1/bots/groups/g1', [{'id': 'bot1', 'name': 'Reminder', 'kind': 'builtin',
        'label': 'Agora built-in bot', 'commands': [{'name': '/remind'}]}])
      ..on('PUT /v1/groups/g1/ai-policy', {'ai_policy': 'read'});
    final m = await api.groupMembers('g1');
    check(m[1].isAgent).isTrue();
    final b = await api.groupBots('g1');
    check(b.single.commands).deepEquals(['/remind']);
    check(b.single.label).equals('Agora built-in bot');
    await api.setGroupAiPolicy('g1', 'read');
    check(fake.lastBody('PUT /v1/groups/g1/ai-policy')).deepEquals({'ai_policy': 'read'});
  });

  test('assistant ask and summarise', () async {
    fake.on('POST /v1/agents/groups/g1/ask', {'answer': 'Key points...', 'label': 'AI assistant', 'delivered': 'response'});
    final a = await api.askGroupAssistant('g1', 'what did we decide?');
    check(a.label).equals('AI assistant');
    check(fake.lastBody('POST /v1/agents/groups/g1/ask')).deepEquals({'text': 'what did we decide?', 'post': false});
    await api.summariseGroup('g1', topic: 'methods');
    check(fake.lastBody('POST /v1/agents/groups/g1/ask'))
      .deepEquals({'text': 'summarize', 'topic': 'methods', 'post': false});
  });

  test('moderation policy, blocks list', () async {
    fake
      ..on('GET /v1/moderation/policy', {'minimum_age': 18, 'summary': ['Be kind'],
        'contact_email': 'safety@agora.example', 'report_response': 'People review reports.'})
      ..on('GET /v1/moderation/blocks', [{'blocked_id': 'u9', 'created_at': null}]);
    final p = await api.moderationPolicy();
    check(p.contactEmail).equals('safety@agora.example');
    check(await api.myBlocks()).deepEquals(['u9']);
  });

  test('settings: AI opt-in, visibility, notification prefs, device unregister', () async {
    fake
      ..on('PUT /v1/agents/settings', {'ai_opt_in': true})
      ..on('PATCH /v1/profile/me', {'user_id': 'me'})
      ..on('GET /v1/notifications/preferences', {'kinds': {'*': {'in_app': true, 'push': false, 'email_digest': false}},
        'quiet_start': '22:00', 'quiet_end': '07:00', 'push_include_body': false})
      ..on('PUT /v1/notifications/preferences', {'kinds': <String, Object?>{}})
      ..on('DELETE /v1/notifications/devices', {'ok': true});
    check((await api.updateAgentSettings(aiOptIn: true)).aiOptIn).isTrue();
    check(fake.lastBody('PUT /v1/agents/settings')).deepEquals({'ai_opt_in': true});
    await api.setVisibility({'bio': 'matches'});
    check(fake.lastBody('PATCH /v1/profile/me')).deepEquals({'visibility': {'bio': 'matches'}});
    final prefs = await api.notificationPrefs();
    check(prefs.kind('chat').push).isFalse(); // falls back to '*'
    await api.updateNotificationPrefs(kinds: {'chat': const KindPrefs(push: true)});
    check(fake.lastBody('PUT /v1/notifications/preferences')).deepEquals({
      'kinds': {'chat': {'in_app': true, 'push': true, 'email_digest': false}}, 'clear_quiet': false});
    await api.unregisterDevice('tok');
    check(fake.last('DELETE /v1/notifications/devices').url.queryParameters).deepEquals({'token': 'tok'});
  });
}
