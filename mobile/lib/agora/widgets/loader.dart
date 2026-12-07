import 'package:material_ui/material_ui.dart';

/// FutureBuilder with a spinner, an error-and-retry state and pull-to-refresh.
class AgoraLoader<T> extends StatefulWidget {
  const AgoraLoader({super.key, required this.load, required this.builder});

  final Future<T> Function() load;
  final Widget Function(BuildContext context, T data, Future<void> Function() reload) builder;

  @override
  State<AgoraLoader<T>> createState() => _AgoraLoaderState<T>();
}

class _AgoraLoaderState<T> extends State<AgoraLoader<T>> {
  late Future<T> _future = widget.load();

  Future<void> _reload() async {
    final f = widget.load();
    setState(() { _future = f; });
    try {
      await f;
    } catch (_) {
      // shown by the builder
    }
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<T>(
      future: _future,
      builder: (context, snap) {
        if (snap.connectionState != ConnectionState.done) {
          return const Center(child: CircularProgressIndicator());
        }
        if (snap.hasError) {
          return Center(child: Padding(
            padding: const EdgeInsets.all(24),
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              Text('Could not load: ${snap.error}', textAlign: TextAlign.center),
              const SizedBox(height: 12),
              FilledButton(onPressed: _reload, child: const Text('Try again')),
            ])));
        }
        return RefreshIndicator(
          onRefresh: _reload,
          child: widget.builder(context, snap.data as T, _reload));
      });
  }
}

void showAgoraSnack(BuildContext context, String text) {
  ScaffoldMessenger.maybeOf(context)?.showSnackBar(SnackBar(content: Text(text)));
}

/// Empty-state list that still supports pull-to-refresh.
Widget emptyList(String text) => ListView(children: [
  Padding(padding: const EdgeInsets.all(32),
    child: Text(text, textAlign: TextAlign.center)),
]);
