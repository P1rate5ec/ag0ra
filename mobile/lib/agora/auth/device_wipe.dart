import 'package:flutter/foundation.dart';
import 'package:flutter/painting.dart';

import '../../model/actions.dart' show logOutAccount;
import '../../model/binding.dart';
import '../../model/settings.dart' show IntGlobalSetting;
import '../services.dart';
import '../vault/vault_keys.dart';

/// The chat (Zulip) accounts stored on this phone.
abstract class ChatSessions {
  /// Logs out every chat account here: unregisters its push device on the chat server,
  /// removes its notifications, deletes its stored API key and cached data.
  Future<void> signOutAll();
}

/// Zulip's own global store (drift database with the accounts and their API keys).
class ZulipChatSessions implements ChatSessions {
  @override
  Future<void> signOutAll() async {
    final store = await ZulipBinding.instance.getGlobalStore();
    for (final id in store.accountIds.toList()) {
      await logOutAccount(store, id);
    }
    await store.settings.setInt(IntGlobalSetting.lastVisitedAccountId, null);
  }
}

/// Secure-store key recording which member the data on this phone belongs to.
const deviceOwnerKey = 'agora.device.owner';

/// Signs the member out and removes what they left on this phone (audit N6), in this order:
/// 1. with [everywhere], ends every session on the server first (`POST /v1/security/sign-out-everywhere`);
///    if that fails it throws and nothing is wiped, so the member is still signed in and can retry;
/// 2. push: unregisters the device and deletes the platform token;
/// 3. chat: logs out every chat account (API keys, cached data, chat push registration);
/// 4. feed: revokes and forgets the feed token;
/// 5. secure storage: every key (remembered calls, app registrations, ...) except, unless [removeVaultKey],
///    the owner marker and that owner's vault seed: the vault private key is never backed up by the phone, so a
///    normal sign-out keeps it for the same member's next sign-in. It is deleted when a different member signs in
///    here ([claimDeviceFor]), on delete account, or when the member ticks "remove my vault key" ([removeVaultKey]);
/// 6. in-memory caches (images, enabled features);
/// 7. Agora sign-in tokens, last, which returns the app to the sign-in screen.
/// Steps 2-6 are best effort each: one failing never stops the others.
Future<void> signOutAndWipe(AgoraServices s, {bool everywhere = false, bool removeVaultKey = false}) async {
  if (everywhere) await s.agora.signOutEverywhere();
  await _step('push', s.push.stop);
  await _step('chat', s.chat.signOutAll);
  await _step('feed', () async => s.mastodonTokens?.signOut());
  await _step('store', () async {
    final owner = await s.store.read(deviceOwnerKey);
    if (owner != null) await migrateLegacyVaultSeed(s, owner);
    final keep = (removeVaultKey || owner == null) ? <String>{} : {deviceOwnerKey, VaultKeys.keyFor(owner)};
    await wipeStore(s, keep: keep);
  });
  _clearMemory(s);
  await s.tokens.signOut();
}

/// Called at every sign-in with the member's Agora user id, before anything is shown:
/// - the phone holds another member's data (owner marker set to someone else): wipe it, keeping only
///   [keep] (the new member's own sign-in tokens), then record the new owner;
/// - no owner marker (fresh install, or an app version from before the marker, audit review R1): record
///   the member as owner and keep everything, so an upgrade never wipes a returning member's vault seed,
///   chats or feed token;
/// - same member: nothing is touched.
/// A vault seed kept under the pre-owner key is moved under the owner's key.
Future<void> claimDeviceFor(AgoraServices s, String userId, {Set<String> keep = const {}}) async {
  final owner = await s.store.read(deviceOwnerKey);
  if (owner != null && owner != userId) {
    await _step('chat', s.chat.signOutAll);
    await _step('feed', () async => s.mastodonTokens?.signOut());
    await _step('store', () => wipeStore(s, keep: keep));
    _clearMemory(s);
  }
  if (owner != userId) await s.store.write(deviceOwnerKey, userId);
  await migrateLegacyVaultSeed(s, userId);
}

/// After a sign-in inside the app (`signInAgain`, which forces the login form and so can switch members):
/// true when the same member came back. A different member is signed out at once, with the normal sign-out
/// wipe, which keeps the owner's vault seed under the owner's key ([signOutAndWipe]); the caller must abort
/// what it was doing. Unknown owner: nothing to compare, true.
Future<bool> confirmSameMember(AgoraServices s) async {
  final owner = await s.store.read(deviceOwnerKey);
  if (owner == null) return true;
  final me = await s.agora.me();
  if (me.userId == owner) return true;
  await signOutAndWipe(s);
  return false;
}

/// Moves a vault seed stored under the pre-owner key ([VaultKeys.key]) to [owner]'s key.
Future<void> migrateLegacyVaultSeed(AgoraServices s, String owner) async {
  final legacy = await s.store.read(VaultKeys.key);
  if (legacy == null) return;
  final scoped = VaultKeys.keyFor(owner);
  if (await s.store.read(scoped) == null) await s.store.write(scoped, legacy);
  await s.store.delete(VaultKeys.key);
}

Future<void> wipeStore(AgoraServices s, {Set<String> keep = const {}}) async {
  for (final k in await s.store.keys()) {
    if (!keep.contains(k)) await s.store.delete(k);
  }
}

void _clearMemory(AgoraServices s) {
  s.launchFeatures.reset();
  final images = PaintingBinding.instance.imageCache;
  images.clear();
  images.clearLiveImages();
}

Future<void> _step(String name, Future<void> Function() run) async {
  try {
    await run();
  } on Object catch (e) {
    debugPrint('Agora sign-out: $name step failed ($e)');
  }
}
