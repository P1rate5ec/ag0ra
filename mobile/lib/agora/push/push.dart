import 'dart:async';

import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';

import '../api/agora_client.dart';

/// Tabs of the Agora shell, in bottom-bar order.
enum AgoraTab { home, discover, chats, notifications, profile }

/// Which tab a tapped push opens. `kind` is the relay's `kind` field
/// (notifications module: `chat.message`, `feed.<type>`, `requests.*`, ...).
AgoraTab tabForNotificationKind(String? kind) {
  final k = kind ?? '';
  if (k.startsWith('chat') || k.startsWith('zulip')) return AgoraTab.chats;
  if (k.startsWith('feed')) return AgoraTab.home;
  if (k.startsWith('request') || k.startsWith('match') || k.startsWith('interview')) {
    return AgoraTab.discover;
  }
  return AgoraTab.notifications;
}

/// A tapped Agora push, as delivered by our relay
/// (`services/agora/modules/notifications`: title + `kind` + `item_id`).
class PushTap {
  const PushTap({this.kind, this.itemId, this.explicitTab});

  factory PushTap.fromData(Map<String, Object?> data) =>
    PushTap(kind: data['kind'] as String?, itemId: data['item_id'] as String?);

  final String? kind;
  final String? itemId;
  /// Set for in-app navigation; pushes derive the tab from [kind].
  final AgoraTab? explicitTab;

  AgoraTab get tab => explicitTab ?? tabForNotificationKind(kind);
}

/// Platform push token + tap events. Real one: [FirebasePushTokenSource].
abstract class PushTokenSource {
  /// `ios` or `android` (matches `DeviceIn.platform`).
  String get platform;

  /// APNs device token on iOS (our relay talks to APNs directly),
  /// FCM registration token on Android. Null if unavailable.
  Future<String?> token();

  Stream<String> get tokenRefresh => const Stream.empty();

  /// Taps on notifications while the app was running or in background.
  Stream<PushTap> get taps => const Stream.empty();

  /// The tap that launched the app, if any.
  Future<PushTap?> initialTap() async => null;

  /// Sign-out: drop this device's push token so the next member gets a fresh one and
  /// nothing sent to the old token (or a server row we failed to delete) reaches the phone.
  Future<void> deleteToken() async {}
}

/// Used in tests and when Firebase is not configured.
class NoPushTokenSource extends PushTokenSource {
  @override
  String get platform => 'android';

  @override
  Future<String?> token() async => null;
}

/// firebase_messaging. Relies on Zulip's `NotificationService.start()`
/// (inside `ZulipApp`) having called `Firebase.initializeApp`, which it only
/// does when the build has Agora's Firebase options (`lib/firebase_options.dart`);
/// otherwise [token] fails and returns null, and the app runs without push.
/// Never run on a device (2026-12-05).
class FirebasePushTokenSource extends PushTokenSource {
  FirebaseMessaging get _fm => FirebaseMessaging.instance;

  @override
  String get platform => defaultTargetPlatform == TargetPlatform.iOS ? 'ios' : 'android';

  @override
  Future<String?> token() async {
    try {
      return platform == 'ios' ? await _fm.getAPNSToken() : await _fm.getToken();
    } on Object catch (e) {
      debugPrint('Agora push: no token ($e)');
      return null;
    }
  }

  @override
  Stream<String> get tokenRefresh => _fm.onTokenRefresh;

  @override
  Future<void> deleteToken() async {
    try {
      await _fm.deleteToken();
    } on Object catch (e) {
      debugPrint('Agora push: could not delete token ($e)');
    }
  }

  @override
  Stream<PushTap> get taps => FirebaseMessaging.onMessageOpenedApp
    .where((m) => m.data.containsKey('kind'))
    .map((m) => PushTap.fromData(m.data.cast<String, Object?>()));

  @override
  Future<PushTap?> initialTap() async {
    try {
      final m = await _fm.getInitialMessage();
      if (m == null || !m.data.containsKey('kind')) return null;
      return PushTap.fromData(m.data.cast<String, Object?>());
    } on Object {
      return null;
    }
  }
}

/// Registers this device with `POST /v1/notifications/devices` after sign-in,
/// re-registers on token refresh, unregisters (`DELETE /devices?token=`) on
/// sign-out, and turns taps into tab requests for the shell.
class PushService {
  PushService({required this.agora, required this.source, this.appVersion = ''});

  final AgoraClient agora;
  final PushTokenSource source;
  final String appVersion;

  /// The shell listens and switches tab.
  final ValueNotifier<PushTap?> lastTap = ValueNotifier(null);

  String? registeredToken;
  StreamSubscription<String>? _refreshSub;
  StreamSubscription<PushTap>? _tapSub;

  Future<void> start() async {
    _tapSub ??= source.taps.listen((t) => lastTap.value = t);
    final initial = await source.initialTap();
    if (initial != null) lastTap.value = initial;
    _refreshSub ??= source.tokenRefresh.listen(_register);
    final t = await source.token();
    if (t != null) await _register(t);
  }

  Future<void> _register(String token) async {
    try {
      await agora.registerDevice(platform: source.platform, token: token, appVersion: appVersion);
      registeredToken = token;
    } on Object catch (e) {
      debugPrint('Agora push: device registration failed ($e)');
    }
  }

  /// In-app navigation to a tab (e.g. "Open chat" after accepting a request).
  void openTab(AgoraTab tab) => lastTap.value = PushTap(kind: 'app.open', explicitTab: tab);

  /// Call before signing out (needs the still-valid access token). Unregisters this
  /// device from the server (the token registered this session, else the current
  /// platform token, so a registration from an earlier app run is removed too), then
  /// deletes the platform token and forgets any pending tap.
  Future<void> stop() async {
    await _refreshSub?.cancel();
    await _tapSub?.cancel();
    _refreshSub = null;
    _tapSub = null;
    String? t = registeredToken;
    try {
      t ??= await source.token();
    } on Object {
      t = null;
    }
    if (t != null) {
      try {
        await agora.unregisterDevice(t);
      } on Object catch (e) {
        debugPrint('Agora push: unregister failed ($e)');
      }
    }
    registeredToken = null;
    await source.deleteToken();
    lastTap.value = null;
  }

}
