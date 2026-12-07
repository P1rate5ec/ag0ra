import 'package:material_ui/material_ui.dart';

import '../api/agora_models.dart';
import '../services.dart';
import '../widgets/loader.dart';
import 'profile.dart' show splitList;

const goalOptions = ['collaborator', 'co-author', 'mentor', 'mentee', 'study group'];
const careerStages = ['undergrad', 'masters', 'phd', 'postdoc', 'faculty', 'industry', 'independent', 'other'];
// TODO(reconcile): pull goal/career-stage options from GET /v1/profile/taxonomy.

/// Multi-step onboarding: a one-time date-of-birth check, then the profile steps defined in
/// profile/service.py (basics, research, goals, open questions; links optional).
class OnboardingFlow extends StatefulWidget {
  const OnboardingFlow({super.key, required this.onDone, this.needsAdultConfirm = true});

  final VoidCallback onDone;
  final bool needsAdultConfirm;

  @override
  State<OnboardingFlow> createState() => _OnboardingFlowState();
}

class _OnboardingFlowState extends State<OnboardingFlow> {
  late int _index = widget.needsAdultConfirm ? 0 : 1;
  bool _busy = false;
  DateTime? _birth;

  final _name = TextEditingController();
  final _bio = TextEditingController();
  final _fields = TextEditingController();
  final _methods = TextEditingController();
  final _topics = TextEditingController();
  final _questions = TextEditingController();
  final _availability = TextEditingController();
  String? _stage;
  final Set<String> _goals = {};

  static const _titles = ['Welcome', 'About you', 'Your research', 'What you are looking for', 'Open questions'];
  static const _stepNames = [null, 'basics', 'research', 'goals', 'open'];

  @override
  void dispose() {
    for (final c in [_name, _bio, _fields, _methods, _topics, _questions, _availability]) {
      c.dispose();
    }
    super.dispose();
  }

  ProfileUpdate _dataFor(String step) => switch (step) {
    'basics' => ProfileUpdate(displayName: _name.text.trim(), bio: _bio.text.trim()),
    'research' => ProfileUpdate(fields: splitList(_fields.text),
      methods: splitList(_methods.text), topics: splitList(_topics.text)),
    'goals' => ProfileUpdate(careerStage: _stage, goals: _goals.toList()),
    _ => ProfileUpdate(
      openQuestions: [for (final l in _questions.text.split('\n')) if (l.trim().isNotEmpty) l.trim()],
      availability: _availability.text.trim()),
  };

  Future<void> _next({bool skip = false}) async {
    final api = AgoraScope.of(context).agora;
    setState(() => _busy = true);
    try {
      if (_index == 0) {
        await api.confirmAge(_birth!);
      } else {
        final step = _stepNames[_index]!;
        await api.saveOnboardingStep(step, skip ? const ProfileUpdate() : _dataFor(step), skip: skip);
      }
      if (_index == _titles.length - 1) {
        widget.onDone();
      } else if (mounted) {
        setState(() => _index++);
      }
    } catch (e) {
      if (mounted) showAgoraSnack(context, 'Could not save: $e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Widget _page() => switch (_index) {
    0 => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      const Text('Agora connects researchers for collaboration, co-authoring, mentoring and study groups.'),
      const SizedBox(height: 16),
      ListTile(key: const Key('birth-date'), contentPadding: EdgeInsets.zero,
        leading: const Icon(Icons.cake_outlined),
        title: Text(_birth == null ? 'Date of birth' : birthDateString(_birth!)),
        subtitle: const Text('Asked once. We keep only the result, never the date.'),
        onTap: () async {
          final now = DateTime.now();
          final d = await showDatePicker(context: context, firstDate: DateTime(now.year - 120),
            lastDate: now, initialDate: _birth ?? DateTime(now.year - 20), helpText: 'Date of birth');
          if (d != null) setState(() => _birth = d);
        }),
    ]),
    1 => Column(children: [
      TextField(controller: _name, decoration: const InputDecoration(labelText: 'Display name')),
      TextField(controller: _bio, maxLines: 4, decoration: const InputDecoration(labelText: 'Short bio')),
    ]),
    2 => Column(children: [
      TextField(controller: _fields, decoration: const InputDecoration(labelText: 'Fields (comma separated)')),
      TextField(controller: _methods, decoration: const InputDecoration(labelText: 'Methods')),
      TextField(controller: _topics, decoration: const InputDecoration(labelText: 'Topics')),
    ]),
    3 => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      DropdownButton<String>(value: _stage, hint: const Text('Career stage'), isExpanded: true,
        items: [for (final s in careerStages) DropdownMenuItem(value: s, child: Text(s))],
        onChanged: (v) => setState(() => _stage = v)),
      const SizedBox(height: 8),
      Wrap(spacing: 6, children: [for (final g in goalOptions) FilterChip(
        label: Text(g), selected: _goals.contains(g),
        onSelected: (on) => setState(() => on ? _goals.add(g) : _goals.remove(g)))]),
    ]),
    _ => Column(children: [
      TextField(controller: _questions, maxLines: 4,
        decoration: const InputDecoration(labelText: 'Open questions (one per line)')),
      TextField(controller: _availability, decoration: const InputDecoration(labelText: 'Availability')),
    ]),
  };

  @override
  Widget build(BuildContext context) {
    final canContinue = !_busy && (_index != 0 || _birth != null);
    return Scaffold(
      appBar: AppBar(title: Text(_titles[_index])),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        LinearProgressIndicator(value: (_index + 1) / _titles.length),
        const SizedBox(height: 16),
        _page(),
        const SizedBox(height: 24),
        Row(mainAxisAlignment: MainAxisAlignment.end, children: [
          if (_index > 0) TextButton(onPressed: _busy ? null : () => _next(skip: true),
            child: const Text('Skip for now')),
          FilledButton(key: const Key('onboarding-next'),
            onPressed: canContinue ? _next : null,
            child: Text(_index == _titles.length - 1 ? 'Finish' : 'Continue')),
        ]),
      ]));
  }
}
