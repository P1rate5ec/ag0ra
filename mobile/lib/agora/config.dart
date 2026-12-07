/// Build-time configuration for the Agora layer of the app.
///
/// Values come from `--dart-define` so one binary per environment can be built
/// without code edits, e.g.:
///
///     flutter run --dart-define=AGORA_API_URL=https://api.agora.example \
///                 --dart-define=AGORA_MASTODON_URL=https://social.agora.example \
///                 --dart-define=AGORA_AUTH_MODE=dev --dart-define=AGORA_DEV_TOKEN=dev:alice
library;

enum AgoraAuthMode {
  /// A fixed bearer token from `AGORA_DEV_TOKEN` (local stacks only).
  dev,

  /// Keycloak OpenID Connect (authorization code + PKCE, refresh grant).
  oidc,
}

class AgoraConfig {
  const AgoraConfig({
    required this.apiBaseUrl,
    required this.mastodonBaseUrl,
    required this.authMode,
    this.devToken = '',
    this.oidcIssuer = '',
    this.oidcClientId = 'agora-mobile',
    this.oidcRedirectUri = 'org.agora.app:/oauth2redirect',
  });

  /// Reads the `--dart-define` values, with dev-friendly defaults.
  factory AgoraConfig.fromEnvironment() {
    const mode = String.fromEnvironment('AGORA_AUTH_MODE', defaultValue: 'dev');
    return AgoraConfig(
      apiBaseUrl: Uri.parse(const String.fromEnvironment(
        'AGORA_API_URL', defaultValue: 'http://10.0.2.2:8000')),
      mastodonBaseUrl: Uri.parse(const String.fromEnvironment(
        'AGORA_MASTODON_URL', defaultValue: 'http://10.0.2.2:3000')),
      authMode: mode == 'oidc' ? AgoraAuthMode.oidc : AgoraAuthMode.dev,
      devToken: const String.fromEnvironment('AGORA_DEV_TOKEN'),
      oidcIssuer: const String.fromEnvironment('AGORA_OIDC_ISSUER',
        defaultValue: 'http://10.0.2.2:8080/realms/agora'),
      // TODO(reconcile): client id / redirect scheme must match infra/keycloak realm export.
      oidcClientId: const String.fromEnvironment('AGORA_OIDC_CLIENT_ID',
        defaultValue: 'agora-mobile'),
    );
  }

  /// Root of our FastAPI services; routes are mounted under `/v1`.
  final Uri apiBaseUrl;

  /// Root of the Mastodon server (feed).
  final Uri mastodonBaseUrl;

  final AgoraAuthMode authMode;
  final String devToken;
  final String oidcIssuer;
  final String oidcClientId;
  final String oidcRedirectUri;
}
