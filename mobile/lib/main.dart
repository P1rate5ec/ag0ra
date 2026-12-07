import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';

import 'agora/app.dart'; // AGORA: Agora shell hosts ZulipApp in its Chats tab
import 'licenses.dart';
import 'log.dart';
import 'model/binding.dart';
import 'notifications/receive.dart';
import 'widgets/share.dart';

// This library defines the Dart entrypoint function for the
// headless Flutter engine used in our iOS "NotificationService" app extension.
// Importing it here causes it to be included in the build.
// ignore: unused_import
import 'notifications/ios_service.dart';

void main() {
  mainInit();
  runApp(const AgoraApp()); // AGORA: was `runApp(const ZulipApp());`
}

/// Everything [main] does short of [runApp].
///
/// This is useful for setup in Patrol-based integration tests.
void mainInit() {
  assert(() {
    debugLogEnabled = true;
    return true;
  }());
  LicenseRegistry.addLicense(additionalLicenses);
  WidgetsFlutterBinding.ensureInitialized();
  LiveZulipBinding.ensureInitialized();
  NotificationService.instance.start();
  ShareService.start();
}
