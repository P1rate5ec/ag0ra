import 'package:firebase_core/firebase_core.dart';

/// Agora's Firebase project, supplied at BUILD time with `--dart-define`s, never from the upstream chat app's project.
///
/// The upstream app (zulip-flutter) shipped its own Firebase identity here (project "zulip-android"). Agora cannot send
/// push through that project and must not present itself as that app, so those identifiers are gone (audit M9). Until
/// Agora's own Firebase + APNs project exists (docs/NEEDS_HUMAN.md), builds carry the placeholders below and
/// [NotificationService.start] skips push registration: the app works, it just gets no push notifications.
///
/// A build with push passes Agora's values (the angle-bracket parts) with `--dart-define`:
/// ```
/// flutter build apk \
///   --dart-define=AGORA_FIREBASE_PROJECT_ID=<project id> \
///   --dart-define=AGORA_FIREBASE_SENDER_ID=<project number> \
///   --dart-define=AGORA_FIREBASE_API_KEY=<public client API key> \
///   --dart-define=AGORA_FIREBASE_ANDROID_APP_ID=1:<project number>:android:<id> \
///   --dart-define=AGORA_FIREBASE_IOS_APP_ID=1:<project number>:ios:<id>
/// ```
/// (or one `--dart-define-from-file=agora_firebase.json` with the same keys). These values are public client
/// identifiers, not secrets, but they belong to Agora's project and are kept out of the repository so a fork or a
/// dev build never registers tokens under Agora's identity by accident.
const _projectId = String.fromEnvironment('AGORA_FIREBASE_PROJECT_ID');
const _senderId = String.fromEnvironment('AGORA_FIREBASE_SENDER_ID');
const _apiKey = String.fromEnvironment('AGORA_FIREBASE_API_KEY');
const _androidAppId = String.fromEnvironment('AGORA_FIREBASE_ANDROID_APP_ID');
const _iosAppId = String.fromEnvironment('AGORA_FIREBASE_IOS_APP_ID');

const _placeholderProject = 'agora-push-not-configured';
const _placeholderSender = '000000000000';

const bool _commonConfigured = _projectId != '' && _senderId != '' && _apiKey != '';

/// Whether this build has Agora's Firebase options for Android (all of the shared values and the Android app id).
const bool kAgoraFirebaseConfiguredAndroid = _commonConfigured && _androidAppId != '';

/// Whether this build has Agora's Firebase options for iOS (all of the shared values and the iOS app id).
const bool kAgoraFirebaseConfiguredIos = _commonConfigured && _iosAppId != '';

/// Options for receiving notifications on Android through Firebase Cloud Messaging (FCM).
///
/// Placeholders when [kAgoraFirebaseConfiguredAndroid] is false; never initialise Firebase with them.
const kFirebaseOptionsAndroid = FirebaseOptions(
  appId: _androidAppId != '' ? _androidAppId : '1:$_placeholderSender:android:0000000000000000',
  messagingSenderId: _senderId != '' ? _senderId : _placeholderSender,
  projectId: _projectId != '' ? _projectId : _placeholderProject,
  apiKey: _apiKey != '' ? _apiKey : _placeholderProject,
);

/// Options for finding the notification token on iOS.
///
/// On iOS, Firebase does not deliver notifications: Agora's relay talks to APNs directly. The Firebase library is a
/// convenient binding for asking the user's permission and getting the APNs token.
/// Placeholders when [kAgoraFirebaseConfiguredIos] is false; never initialise Firebase with them.
const kFirebaseOptionsIos = FirebaseOptions(
  appId: _iosAppId != '' ? _iosAppId : '1:$_placeholderSender:ios:0000000000000000',
  messagingSenderId: _senderId != '' ? _senderId : _placeholderSender,
  projectId: _projectId != '' ? _projectId : _placeholderProject,
  apiKey: _apiKey != '' ? _apiKey : _placeholderProject,
);
