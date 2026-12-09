import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:http/http.dart' as http;

import 'api/agora_client.dart';
import 'api/json_http.dart';
import 'api/mastodon.dart';
import 'auth/device_wipe.dart';
import 'auth/mastodon_token_provider.dart';
import 'auth/oidc_browser.dart';
import 'auth/token_provider.dart';
import 'auth/token_store.dart';
import 'config.dart';
import 'features/features_client.dart';
import 'features/launch_features.dart';
import '../notifications/receive.dart';
import 'push/push.dart';

/// The Agora-side clients, made available to Agora screens.
class AgoraServices {
  AgoraServices({required this.agora, required this.mastodon, required this.tokens,
    TokenStore? store, PushService? push, FeaturesClient? features, this.mastodonTokens,
    ChatSessions? chat, LaunchFeatures? launchFeatures})
    : store = store ?? MemoryTokenStore(),
      features = features ?? FeaturesClient(agora.http),
      chat = chat ?? ZulipChatSessions(),
      launchFeatures = launchFeatures ?? LaunchFeatures(agora.http),
      push = push ?? PushService(agora: agora, source: NoPushTokenSource());

  factory AgoraServices.fromConfig(AgoraConfig config, {http.Client? client}) {
    final store = SecureTokenStore();
    final browser = AppAuthBrowser();
    final TokenProvider tokens = switch (config.authMode) {
      AgoraAuthMode.dev => DevTokenProvider(config.devToken),
      AgoraAuthMode.oidc => KeycloakTokenProvider(
        issuer: config.oidcIssuer, clientId: config.oidcClientId,
        redirectUri: config.oidcRedirectUri, httpClient: client,
        store: store, browser: browser),
    };
    // Mastodon needs its own OAuth token (auth/README.md); dev mode reuses the dev token.
    final mastodonTokens = config.authMode == AgoraAuthMode.oidc
      ? MastodonTokenProvider(baseUrl: config.mastodonBaseUrl, store: store,
          browser: browser, httpClient: client)
      : null;
    final agora = AgoraClient(JsonHttp(baseUrl: config.apiBaseUrl, tokens: tokens, client: client));
    return AgoraServices(
      tokens: tokens,
      store: store,
      agora: agora,
      // Without Agora's Firebase options in this build (lib/firebase_options.dart) there is no push: no token source.
      push: PushService(agora: agora,
        source: NotificationService.pushConfiguredFor(defaultTargetPlatform)
          ? FirebasePushTokenSource() : NoPushTokenSource()),
      mastodonTokens: mastodonTokens,
      mastodon: MastodonClient(JsonHttp(baseUrl: config.mastodonBaseUrl,
        tokens: mastodonTokens ?? tokens, client: client)),
    );
  }

  final AgoraClient agora;
  final MastodonClient mastodon;
  final TokenProvider tokens;
  final TokenStore store;
  final PushService push;
  final FeaturesClient features;

  /// The chat accounts on this phone (logged out on sign-out, auth/device_wipe.dart).
  final ChatSessions chat;

  /// Features enabled for this member (`GET /v1/features`); core only until known.
  final LaunchFeatures launchFeatures;

  /// Mastodon OAuth token (Keycloak mode); null when Mastodon shares [tokens] (dev mode, tests).
  final TokenProvider? mastodonTokens;
}

class AgoraScope extends InheritedWidget {
  const AgoraScope({super.key, required this.services, required super.child});

  final AgoraServices services;

  static AgoraServices of(BuildContext context) {
    final scope = context.dependOnInheritedWidgetOfExactType<AgoraScope>();
    assert(scope != null, 'No AgoraScope above this widget');
    return scope!.services;
  }

  @override
  bool updateShouldNotify(AgoraScope oldWidget) => services != oldWidget.services;
}
