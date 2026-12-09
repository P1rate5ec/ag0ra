import 'dart:convert';

import 'package:material_ui/material_ui.dart';

import '../services.dart';
import '../vault/vault_crypto.dart';
import '../vault/vault_fingerprint.dart';
import '../vault/vault_keys.dart';
import '../widgets/loader.dart';
import 'features_client.dart';
import 'vault_key_change.dart';
import '../widgets/agora_glyph.dart';

/// Idea Vault: list, create, open. Content is encrypted on the phone;
/// the server only gets ciphertext plus a SHA-256 that is sealed with a
/// timestamp (proof the idea existed then). Sharing is on the web for now.
class VaultScreen extends StatelessWidget {
  const VaultScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final s = AgoraScope.of(context);
    final keys = VaultKeys(s.store, s.features);
    return Scaffold(
      appBar: AppBar(title: const Text('Idea Vault')),
      floatingActionButton: Builder(builder: (context) => FloatingActionButton(
        tooltip: 'New entry', child: const Icon(Icons.add),
        onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(
          builder: (_) => NewVaultEntryScreen(keys: keys))))),
      body: AgoraLoader<(VaultIdentity?, VaultKeyExists?, List<(VaultEntry, String)>)>(
        load: () async {
          VaultIdentity? me;
          VaultKeyExists? exists;
          try {
            me = await keys.identity();
          } on VaultKeyExists catch (e) {
            exists = e;  // another key is registered: never replaced without the member's say-so
          }
          final list = await s.features.vaultEntries();
          return (me, exists, [for (final e in list) (e, await _title(e, me, s.features))]);
        },
        builder: (context, data, reload) {
          final (me, exists, entries) = data;
          return ListView(children: [
            const ListTile(leading: AgoraGlyph('key'), title: Text(
              'Encrypted on your device; not independently reviewed yet. The timestamp proves the entry existed then; it is not a patent '
              'or legal advice.')),
            if (me != null) ListTile(
              title: const Text('This phone\'s vault key'),
              subtitle: SelectableText(formatFingerprint(vaultFingerprint(me.publicKeyB64))),
              isThreeLine: true),
            if (exists != null) ListTile(
              leading: const Icon(Icons.warning_amber),
              title: const Text('Your account has a vault key from another device'),
              subtitle: Text('Fingerprint ${formatFingerprint(exists.currentFingerprint ?? '')}\n'
                'Entries locked to it cannot be opened on this phone. Replacing it is possible but has consequences.'),
              isThreeLine: true,
              trailing: TextButton(
                onPressed: () async {
                  if (await replaceVaultKeyFlow(context, keys, exists) != null) await reload();
                },
                child: const Text('Replace'))),
            if (entries.isEmpty) const ListTile(title: Text('No entries yet.')),
            for (final (e, title) in entries) ListTile(
              title: Text(title),
              subtitle: Text([e.kind, if (e.timestamp != null) 'sealed ${e.timestamp}'].join(' · ')),
              onTap: me == null ? null : () => Navigator.of(context).push(MaterialPageRoute<void>(
                builder: (_) => VaultEntryScreen(entryId: e.id, identity: me)))),
          ]);
        }));
  }

  /// Titles are in `encrypted_meta`, so they need the entry key: list rows
  /// carry no wrapped key, so fetch the entry. Falls back to a generic title.
  static Future<String> _title(VaultEntry e, VaultIdentity? me, FeaturesClient c) async {
    if (e.encryptedMeta == null) return 'Untitled ${e.kind}';
    if (me == null) return 'Locked entry (key on another device)';
    try {
      final full = await c.vaultEntry(e.id);
      final k = await unwrapKey(full.ownerWrappedKey!, me);
      return str((await decryptMeta(full.encryptedMeta, k))?['title'], 'Untitled');
    } on Object {
      return 'Locked entry (key on another device)';
    }
  }
}

String str(Object? v, String fallback) => v is String && v.isNotEmpty ? v : fallback;

class NewVaultEntryScreen extends StatefulWidget {
  const NewVaultEntryScreen({super.key, required this.keys});

  final VaultKeys keys;

  @override
  State<NewVaultEntryScreen> createState() => _NewVaultEntryScreenState();
}

class _NewVaultEntryScreenState extends State<NewVaultEntryScreen> {
  final _title = TextEditingController();
  final _body = TextEditingController();
  bool _busy = false;

  @override
  void dispose() {
    _title.dispose();
    _body.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_body.text.trim().isEmpty) return;
    setState(() => _busy = true);
    final features = AgoraScope.of(context).features;
    try {
      VaultIdentity me;
      try {
        me = await widget.keys.identity();
      } on VaultKeyExists catch (e) {
        if (!mounted) return;
        final replaced = await replaceVaultKeyFlow(context, widget.keys, e);
        if (replaced == null) return;
        me = replaced;
      }
      final enc = await encryptEntry(utf8.encode(_body.text), me.publicKeyB64,
        title: _title.text.trim().isEmpty ? null : _title.text.trim());
      await features.createVaultEntry(enc.body);
      if (mounted) Navigator.pop(context, true);
    } catch (e) {
      if (mounted) showAgoraSnack(context, 'Could not save: $e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('New vault entry'), actions: [
      TextButton(onPressed: _busy ? null : _save, child: const Text('Encrypt and save')),
    ]),
    body: ListView(padding: const EdgeInsets.all(16), children: [
      TextField(controller: _title, decoration: const InputDecoration(labelText: 'Title (encrypted)')),
      TextField(controller: _body, maxLines: 12,
        decoration: const InputDecoration(labelText: 'Idea (encrypted on this phone)')),
    ]));
}

class VaultEntryScreen extends StatelessWidget {
  const VaultEntryScreen({super.key, required this.entryId, required this.identity});

  final String entryId;
  final VaultIdentity identity;

  @override
  Widget build(BuildContext context) {
    final c = AgoraScope.of(context).features;
    return Scaffold(
      appBar: AppBar(title: const Text('Vault entry')),
      body: AgoraLoader<(VaultEntry, String, bool)>(
        load: () async {
          final e = await c.vaultEntry(entryId);
          final k = await unwrapKey(e.ownerWrappedKey!, identity);
          final clear = await decryptEntry(e.ciphertext!, e.nonce!, k);
          return (e, utf8.decode(clear), await sha256Hex(clear) == e.sha256);
        },
        builder: (context, data, _) {
          final (e, text, hashOk) = data;
          return ListView(padding: const EdgeInsets.all(16), children: [
            SelectableText(text),
            const Divider(),
            Text('SHA-256 ${e.sha256}', style: Theme.of(context).textTheme.bodySmall),
            Text(hashOk ? 'Content matches the sealed hash.' : 'Warning: content does not match the sealed hash.'),
            if (e.timestamp != null) Text('Sealed at ${e.timestamp}'),
          ]);
        }));
  }
}
