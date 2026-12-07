import 'package:material_ui/material_ui.dart';

import '../services.dart';
import '../widgets/agora_mark.dart';

/// Shown when Keycloak mode has no saved session. One button opens the
/// system browser (authorization code + PKCE, `agora-mobile` client).
class SignInScreen extends StatefulWidget {
  const SignInScreen({super.key, required this.onSignedIn});

  final VoidCallback onSignedIn;

  @override
  State<SignInScreen> createState() => _SignInScreenState();
}

class _SignInScreenState extends State<SignInScreen> {
  bool _busy = false;
  String? _error;

  Future<void> _signIn() async {
    setState(() { _busy = true; _error = null; });
    try {
      await AgoraScope.of(context).tokens.signIn();
      if (mounted) widget.onSignedIn();
    } catch (e) {
      if (mounted) setState(() => _error = 'Sign-in did not complete. ($e)');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(body: SafeArea(child: Center(child: Padding(
    padding: const EdgeInsets.all(32),
    child: Column(mainAxisSize: MainAxisSize.min, children: [
      const AgoraMark(size: 72),
      const SizedBox(height: 12),
      Text('Agora', style: Theme.of(context).textTheme.displaySmall),
      const SizedBox(height: 8),
      const Text('Find people to think with.', textAlign: TextAlign.center),
      const SizedBox(height: 32),
      FilledButton.icon(
        onPressed: _busy ? null : _signIn,
        icon: const Icon(Icons.login),
        label: const Text('Sign in or create an account')),
      const SizedBox(height: 12),
      const Text('You sign in once on the Agora login page; chat and feed use the same account.',
        textAlign: TextAlign.center, style: TextStyle(fontSize: 12)),
      if (_error != null) Padding(padding: const EdgeInsets.only(top: 16),
        child: Text(_error!, textAlign: TextAlign.center,
          style: TextStyle(color: Theme.of(context).colorScheme.error))),
    ])))));
}
