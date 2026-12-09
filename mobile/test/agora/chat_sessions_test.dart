import 'package:checks/checks.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:zulip/agora/auth/device_wipe.dart';
import 'package:zulip/model/settings.dart';
import 'package:zulip/notifications/receive.dart';

import '../example_data.dart' as eg;
import '../fake_async.dart';
import '../model/binding.dart';
import '../model/test_store.dart';

/// Audit N6: Agora sign-out logs out every chat account stored by Zulip's global store.
void main() {
  TestZulipBinding.ensureInitialized();

  test('ZulipChatSessions.signOutAll removes every chat account and the last-visited one',
      () => awaitFakeAsync((async) async {
    addTearDown(testBinding.reset);
    addTearDown(NotificationService.debugReset);
    NotificationService.instance.token = ValueNotifier('fcm-1');
    final global = testBinding.globalStore;
    await global.add(eg.selfAccount, eg.initialSnapshot());
    await global.add(eg.otherAccount, eg.initialSnapshot());
    await global.setLastVisitedAccount(eg.otherAccount.id);
    check(global.accountIds.length).equals(2);

    final future = ZulipChatSessions().signOutAll();
    async.elapse(TestGlobalStore.removeAccountDuration * 3);
    await future;

    check(global.accountIds).isEmpty();
    check(global.lastVisitedAccount).isNull();
    check(global.settings.getInt(IntGlobalSetting.lastVisitedAccountId)).isNull();
  }));
}
