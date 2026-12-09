import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../widgets/app.dart' show ZulipApp;
import 'auth/device_wipe.dart';
import 'auth/sign_in_screen.dart';
import 'auth/token_provider.dart' show KeycloakTokenProvider;
import 'config.dart';
import 'screens/onboarding.dart';
import 'services.dart';
import 'shell.dart';
import 'theme.dart';

/// Root widget of the Agora app. Wraps Zulip's unmodified [ZulipApp] in the
/// Chats tab of [AgoraShell]. Wired in from `lib/main.dart` (one-line edit).
class AgoraApp extends StatefulWidget {
  const AgoraApp({super.key, this.services, this.chats});

  /// Injected in tests; built from `--dart-define`s otherwise.
  final AgoraServices? services;

  /// Chats tab content; defaults to Zulip's app.
  final Widget? chats;

  @override
  State<AgoraApp> createState() => _AgoraAppState();
}

class _AgoraAppState extends State<AgoraApp> {
  late final AgoraServices _services =
    widget.services ?? AgoraServices.fromConfig(AgoraConfig.fromEnvironment());

  @override
  Widget build(BuildContext context) => AgoraScope(
    services: _services,
    child: MaterialApp(
      title: AgoraBrand.name,
      debugShowCheckedModeBanner: false,
      theme: AgoraBrand.theme(Brightness.light),
      darkTheme: AgoraBrand.theme(Brightness.dark),
      home: AgoraGate(chats: widget.chats ?? const ZulipApp())));
}

/// Shows onboarding until the account has passed the age check and the required
/// profile steps are done, then the shell.
class AgoraGate extends StatefulWidget {
  const AgoraGate({super.key, required this.chats});

  final Widget chats;

  @override
  State<AgoraGate> createState() => _AgoraGateState();
}

enum _GateState { loading, signIn, onboarding, ready, error }

class _AgoraGateState extends State<AgoraGate> {
  _GateState _state = _GateState.loading;
  bool _needsAdult = true;
  Object? _error;

  AgoraServices? _services;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final s = AgoraScope.of(context);
    if (!identical(s, _services)) {
      _services?.tokens.removeListener(_onAuthChanged);
      _services = s..tokens.addListener(_onAuthChanged);
    }
    if (_state == _GateState.loading) _start();
  }

  @override
  void dispose() {
    _services?.tokens.removeListener(_onAuthChanged);
    super.dispose();
  }

  /// Signed out elsewhere (Settings, or a refresh that failed): back to sign-in.
  void _onAuthChanged() async {
    final s = _services!;
    if (!s.tokens.interactive || _state == _GateState.signIn) return;
    if (await s.tokens.accessToken() == null && mounted) {
      setState(() => _state = _GateState.signIn);
    }
  }

  Future<void> _start() async {
    final s = AgoraScope.of(context);
    if (s.tokens.interactive && !await s.tokens.restore()) {
      if (mounted) setState(() => _state = _GateState.signIn);
      return;
    }
    await _check();
  }

  Future<void> _check() async {
    final services = AgoraScope.of(context);
    final api = services.agora;
    try {
      final me = await api.me();
      // Data left by another member (or of unknown owner) is wiped before anything is shown (audit N6).
      await claimDeviceFor(services, me.userId, keep: {KeycloakTokenProvider.storeKey});
      final ob = await api.onboarding();
      if (!mounted) return;
      setState(() {
        _needsAdult = !me.ageChecked;
        _state = (!me.ageChecked || !ob.completed) ? _GateState.onboarding : _GateState.ready;
      });
      // Register for push once signed in (no-op without a token source).
      unawaited(services.push.start());
      // Which non-core features to show (core only until known, or if the server has no answer).
      unawaited(services.launchFeatures.refresh());
    } catch (e) {
      if (!mounted) return;
      setState(() { _error = e; _state = _GateState.error; });
    }
  }

  @override
  Widget build(BuildContext context) => switch (_state) {
    _GateState.loading => const Scaffold(body: Center(child: CircularProgressIndicator())),
    _GateState.signIn => SignInScreen(onSignedIn: () {
      setState(() => _state = _GateState.loading);
      _check();
    }),
    _GateState.onboarding => OnboardingFlow(needsAdultConfirm: _needsAdult,
      onDone: () => setState(() => _state = _GateState.ready)),
    _GateState.ready => AgoraShell(chats: widget.chats),
    _GateState.error => Scaffold(body: Center(child: Padding(
      padding: const EdgeInsets.all(24),
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        Text('Could not reach Agora: $_error', textAlign: TextAlign.center),
        const SizedBox(height: 12),
        FilledButton(onPressed: () {
          setState(() => _state = _GateState.loading);
          _check();
        }, child: const Text('Try again')),
        TextButton(onPressed: () => setState(() => _state = _GateState.ready),
          child: const Text('Continue to chats')),
      ])))),
  };
}
