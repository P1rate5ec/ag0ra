/**
 * Open-source notices and the source-code offer (third-pass N20). This page, and only this page, names the
 * open-source programs Agora runs: the feed engine's licence (AGPL-3.0, section 13) requires offering its source to
 * everyone who uses it over the network, and licence notices must name what they cover. Everywhere else members
 * only see "Agora" (the founder's branding rule); the help/terms/privacy texts keep their "no engine names" test.
 * The exact release must match infra/docker-compose.yml (a vitest compares them).
 */
export const FEED_ENGINE = { name: "Mastodon", version: "v4.7.3", licence: "GNU Affero General Public License v3.0 (AGPL-3.0)",
  upstream: "https://github.com/mastodon/mastodon/tree/v4.7.3" } as const;

export const OTHER_COMPONENTS = [
  { name: "Zulip", role: "chat", licence: "Apache License 2.0", url: "https://github.com/zulip/zulip" },
  { name: "Keycloak", role: "sign-in", licence: "Apache License 2.0", url: "https://github.com/keycloak/keycloak" },
  { name: "Jitsi Meet", role: "video calls", licence: "Apache License 2.0", url: "https://github.com/jitsi/jitsi-meet" },
] as const;

/** Where the feed engine's edge serves the files Agora mounts over the release (infra/engine-brand/edge/feed-engine.conf). */
export const SOURCE_OFFER_PATH = "/agora-engine/source/";
