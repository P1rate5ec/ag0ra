import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:zulip/notifications/receive.dart';

Future<void> testExecutable(FutureOr<void> Function() testMain) async {
  // Enable these checks.  See this property's doc, which is basically
  // an apology for the fact that (for historical reasons) it isn't
  // the default.
  WidgetController.hitTestWarningShouldBeFatal = true;

  // Exercise the push path with the fake Firebase binding even though test builds carry no
  // Agora Firebase options (lib/firebase_options.dart).
  NotificationService.debugAssumePushConfigured = true;

  await testMain();
}
