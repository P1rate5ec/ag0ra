# Push on the branded app (`lib/agora/push/`)

## Built (tested with a fake token source; never run on a device)

- `PushService.start()` after sign-in: gets the platform token from `PushTokenSource` and registers it with
  `POST /v1/notifications/devices {platform: ios|android, token, app_version}` (notifications/router.py
  `DeviceIn`); re-registers on token refresh; `stop()` (sign-out, account deletion) calls
  `DELETE /v1/notifications/devices?token=`.
- iOS registers the **APNs device token** (`getAPNSToken`), because our relay talks to APNs directly
  (`APNsProvider`); Android registers the **FCM registration token** (`FCMProvider`, HTTP v1).
- Taps: `FirebaseMessaging.onMessageOpenedApp` / `getInitialMessage` with our relay payload
  (`kind`, `item_id`) become a `PushTap`; `AgoraShell` switches to the tab from `tabForNotificationKind`
  (`chat*` -> Chats, `feed*` -> Home, `request*`/`match*`/`interview*` -> Discover, else Notifications).

## How Zulip's own push path is replaced

Upstream (`lib/notifications/receive.dart`, `lib/model/push_device.dart`, `lib/notifications/open.dart`):
`NotificationService.start()` initialised Firebase with **Zulip's** project (`lib/firebase_options.dart`; removed, see below), gets the
FCM token (Android) or APNs token (iOS), and registers it **with each Zulip server** (`POST users/me/android_gcm_reg_id`,
`users/me/apns_device_token`, or the newer `mobile_push/register` E2EE flow). The Zulip server then sends to
Zulip's push bouncer (push.zulipchat.com), which only holds credentials for the official Zulip apps.

For Agora:
1. `lib/firebase_options.dart` no longer carries Zulip's project (audit M9): Agora's Firebase options come from
   `--dart-define`s at build time (`AGORA_FIREBASE_PROJECT_ID`, `_SENDER_ID`, `_API_KEY`, `_ANDROID_APP_ID`,
   `_IOS_APP_ID`; that file's doc). Without them (every build until the founder creates Agora's Firebase + APNs project,
   docs/NEEDS_HUMAN.md) `NotificationService.start()` skips Firebase and push registration and the app runs without
   push (tested in `test/notifications/receive_test.dart`). With them, the upstream code registers the token with our
   Zulip server unchanged.
2. Our Zulip server's `PUSH_NOTIFICATION_BOUNCER_URL` points at Agora's API; `POST /v1/notifications/relay/zulip`
   accepts the bouncer-shaped request and delivers through our APNs/FCM providers. Zulip's own payload format
   (`zulip_flutter` Android data messages, iOS `notification_url`) is passed through, so upstream's
   `NotificationDisplayManager` and `NotificationOpenService` keep displaying and opening chat notifications.
3. Agora's own notifications (requests, feed, groups) are sent by the notifications module to the token registered
   here, with `kind` + `item_id`; taps go to the shell, not to Zulip's open service.
UNVERIFIED: the bouncer field names (see the notifications README), whether upstream's Android display manager
ignores non-Zulip data messages cleanly (it should: it checks for Zulip's payload fields), and iOS tap delivery
for non-Zulip payloads through `onMessageOpenedApp` while upstream also handles taps natively.
