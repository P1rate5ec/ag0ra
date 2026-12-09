# Agora branding for the two engines

Rule: members only ever see the name **Agora**. No Zulip or Mastodon names or logos. The Agora logo is the Eridian glyph
for "stars" (masters in `logo/`, draft status: the founder has chosen it, not yet reviewed in place). The wordmark is the mark plus
the text "Agora", and every icon and the link-preview card is generated from the masters (`assets/agora-*`).
Everything here is configuration, uploaded assets, the engines' own custom-CSS/admin features, or (chat only) reverse-proxy
injection. No engine code is edited or forked, so upstream patches stay easy.

| file | what |
|---|---|
| `tokens.json`, `tokens.css` | Agora Dusk design tokens (colours, font stack, radii); `tokens.css` exposes them as `--agora-*` custom properties, dark by default, light under `prefers-color-scheme: light` |
| `glyphs.json`, `scripts/gen-glyphs.mjs` | typographic icons: one kanji per meaning (routes, tool groups, statuses); single source for `web/src/lib/glyphs.ts` and `mobile/lib/agora/glyphs.dart` (regenerate with `node infra/branding/scripts/gen-glyphs.mjs`; tests on both sides fail on drift). The engines keep their own icon sets (not replaceable by config); their icons already take the muted text colour from the tokens |
| `agora-feed.css` | feed engine skin; stored in Mastodon's own "Custom CSS" setting |
| `agora-chat.css` | chat engine skin; served and linked by the edge proxy (Zulip has no custom-CSS setting) |
| `fonts/` | JetBrains Mono woff2 (latin 400/500/700/800, 400 italic; from `@fontsource/jetbrains-mono` 5.3.0), `OFL.txt` (SIL OFL 1.1), `jetbrains-mono.css` (`@font-face` rules pointing at `/agora-brand/fonts/`) |
| `scripts/pin-tokens.py` | re-emits the two token sets of `tokens.css` under an engine's own dark/light selectors (used by the apply/build scripts) |
| `logo/` | vector masters: `agora-mark.svg` (currentColor), `agora-mark-dusk.svg` (lavender + pink), `agora-app-icon.svg` (1024 rounded square on `#15111e`) |
| `assets/` | `agora-icon-{1024,512,192,180,64,32,16}.png` (rounded; 180 is a full-bleed square for iOS), `agora-icon-maskable-{512,192}.png` (glyph inside the 80% safe zone, full-bleed), `agora-icon-square-1024.png`, `agora-favicon.svg` (switches colour with `prefers-color-scheme`), `agora-favicon.ico` (16/32/48), `agora-thumbnail-1200x630.png` (mark + "Agora" in JetBrains Mono + アイデアの自由市場 in a system CJK font). Rendered from `logo/` with Playwright/Pillow; to regenerate, re-render the SVGs at those sizes (the glyph is never redrawn) |
| `scripts/apply-feed.sh [container]` | idempotent: site title, descriptions, custom CSS (tokens + feed css), favicon/app icon/thumbnail uploads (the Agora logo), via `bin/rails runner` |
| `scripts/apply-chat.sh` | idempotent: organization name, description, icon and logo (day + night) through Zulip's REST admin API (`PATCH /api/v1/realm`, `POST /api/v1/realm/icon`, `POST /api/v1/realm/logo`) |
| `scripts/build-edge.sh` | builds `dist-chat/` (git-ignored): font faces + tokens + pinned tokens + chat css as one file, favicon (svg, png, ico), icon, blank logo, `fonts/` for the edge to serve |
| `edge/zulip-brand.conf` | nginx include for the chat edge: serves the css/icons/fonts, rewrites a few HTML strings, links the stylesheet |
| `edge/mastodon-brand.conf` | nginx include for the feed edge: serves `/agora-brand/fonts/` on the feed's own origin |
| `edge/test-zulip-edge.conf`, `edge/test-mastodon-edge.conf` | standalone edges used to test the includes next to the harness edges |

Logo (draft, 2026-12-06): the mark replaces the neutral placeholder squares, and sits beside the text "Agora" where an engine
logo was hidden (feed: section 4 of `agora-feed.css`; chat: the "Wordmark" block). The css carries the dusk mark as a `data:`
URI (`--agora-mark`), so nothing extra has to be served; re-run the apply scripts after any change. Zulip also gets the
mark through its official organization-logo upload (`POST /api/v1/realm/logo`, day and night). If the founder changes the logo,
replace `logo/`, regenerate `assets/`, and update the `--agora-mark` data URI in the two css files.

## Applying

- Feed: `scripts/apply-feed.sh` (harness container `agora-live-local-mastodon-web-1`; production: pass the `mastodon-web` container). Re-run after any change to the css, tokens or assets; the css is served as `/css/custom-<hash>.css`. Needs `python3` on the host (token pinning).
- Feed fonts (proxy-level, **not an engine change**): the edge in front of Mastodon must serve `infra/branding/fonts/` at `/agora-brand/fonts/`. nginx: mount it read-only at `/srv/agora-brand/fonts` and `include edge/mastodon-brand.conf` in the server block. Production Caddy (`social.{$DOMAIN}`), proposed, not applied: mount `./branding/fonts:/srv/agora-brand/fonts:ro` into the `caddy` service and add, above the `reverse_proxy` lines, `handle_path /agora-brand/fonts/* { root * /srv/agora-brand/fonts; header Cache-Control "public, max-age=2592000"; file_server }` (stock Caddy, no module needed). Without it the feed falls back to the system monospace font; nothing breaks.
- Chat settings: `scripts/apply-chat.sh` (reads the owner's key from the harness container; in production export `ZULIP_URL`, `ZULIP_EMAIL`, `ZULIP_API_KEY`).
- Chat edge (proxy-level, **not an engine change**): run `scripts/build-edge.sh` (re-run after any css/token change; nginx needs no reload for css, only for `zulip-brand.conf` changes), mount `dist-chat/` read-only at `/srv/agora-brand` in the proxy that fronts Zulip, `include` `edge/zulip-brand.conf` inside that server block, and add `proxy_set_header Accept-Encoding "";` to its `location /` (nginx does not inherit `proxy_set_header` into a location that sets its own; sub_filter needs uncompressed responses). The harness edge file is `infra/live-local/zulip/nginx.conf`; it is not changed by this lane.
- Production Caddy (`infra/caddy/Caddyfile`, `chat.{$DOMAIN}`): stock Caddy cannot rewrite response bodies (it needs the third-party `replace-response` module). Proposal: keep Caddy for TLS and point `chat.{$DOMAIN}` at a small nginx container that carries `edge/zulip-brand.conf` and proxies to `zulip:80`. Proposed only; the Caddyfile is untouched.

## Agora Dusk theme (2026-12-06)

Both engines now wear the same theme as the Agora web app: dark default (`#15111e` page, `#1d1729` surfaces,
light-purple `#bb9af7` accent, green focus ring), light variant, JetBrains Mono everywhere, radii 6/10/14.

- **One source of values.** `tokens.css` (from `tokens.json`) holds every colour. The engine stylesheets only map the
  engines' own variables onto `--agora-*`; they never repeat a hex value (exception: the feed's static grey/indigo
  ramps, re-tinted so a stray raw ramp use still looks right).
- **Follows the member's choice.** Both engines let a member choose auto/dark/light and mark the result on `<html>`
  (feed: `data-color-scheme="dark|light"`, with "auto" resolved by Mastodon's inline script; chat: class
  `dark-theme`, `color-scheme-automatic`, or none for light). `scripts/pin-tokens.py` re-emits the dark and light
  token sets from `tokens.css` under exactly those selectors, so explicit choices win over the system setting and
  "auto" follows `prefers-color-scheme` like the web app. Logged-out chat pages (portico) have no theme class and no dark
  mode of their own; they follow the system setting.
- **Feed (Mastodon 4.7.3).** 4.7 builds the whole UI from semantic `--color-text-*`, `--color-bg-*`,
  `--color-border-*` tokens plus `--font-*`, `--radius-*`, `--outline-focus-default` (read from the image:
  `app/javascript/styles/mastodon/tokens/theme/_{base,dark,light}.scss`, `basics.scss`). `agora-feed.css` re-points
  those at the Agora tokens on `html[data-color-scheme]`, plus a few class-level nudges: boost green
  (`.icon-button.active:has(.icon-retweet)`), favourite pink (`--color-text-favourite-highlight`), hashtags magenta,
  links/mentions accent, inputs, primary buttons, the server-rendered sign-in/authorize/settings pages.
- **Chat (Zulip 11.6).** The logged-in app keeps its palette as about 550 `--color-*` custom properties on `:root`, each a compiled
  `light-dark()` pair. `agora-chat.css` re-points about 230 of them (surfaces, text, links, code, mentions, reactions, borders,
  focus, brand buttons, compose, banners, unread, presence) on `html:root:root`, so the dark and light halves both
  change. No hashed class names. The portico (login, sign-up, reset, first-login terms) has hard-coded colours, so
  it is themed through its stable template classes.
- **Fonts, no CDN.** `fonts/` is served by each engine's edge at `/agora-brand/fonts/` on the engine's **own origin**.
  Why not the web app's `/fonts/jetbrains-mono/` with CORS, or `data:` URIs in the custom CSS: Mastodon sends
  `Content-Security-Policy: font-src 'self' <assets host>` (`config/initializers/content_security_policy.rb`), which
  refuses both. A same-origin path on the edge is the only option that needs no engine change and no SiteUpload.
- **Swaps for leftover engine visuals**, all config/edge: feed default avatar (the mascot at
  `/avatars/original/missing.png`) hidden behind a neutral tile; feed settings-sidebar logo image hidden, "Back to Mastodon" link
  text swapped by css; chat navbar logo slot (`/static/images/logo/zulip-org-logo.svg`) blanked at the edge and replaced by a
  text wordmark; chat "Z" loading mark hidden through `--color-zulip-logo*`; chat system-bot avatars
  (`/static/images/static_avatars/*.png`) replaced by the Agora icon at the edge; first-login "Welcome to Zulip"
  and "this Zulip organization" rewritten; the newsletter checkbox (Zulip's newsletter, on by default) hidden and its
  field renamed at the edge so the engine never receives it.
- **Seen live 2026-12-06** in the harness (Mastodon 4.7.3 behind `edge/test-mastodon-edge.conf` on :58191; Zulip 11.6
  behind the harness chat edge on :58100 with the includes from this folder), Playwright screenshots in
  `/mnt/project-files/agora-theme/engines/`: feed sign-in/about/home (dark, light), feed settings, feed home with an
  explicit "light" choice on a dark system, chat login (dark, light), chat first-login page, chat inbox and message
  feed (dark, light), chat app with an explicit "dark" choice on a light system. `document.fonts.check()` confirmed
  JetBrains Mono loaded on both engines.

## Harness quirk seen while verifying

Both engines emit absolute `https://localhost/...` (Mastodon) and `https://chat.localhost/...` (Zulip; `zulip.local` before 2026-12-06) asset URLs, which do not resolve over the plain-http harness ports, so the engine stylesheets (and the injected Agora css, in the feed) do not load when you open `http://localhost:58090` directly. The screenshots map those origins to the harness ports inside Playwright. Not a branding defect; the real stack has real https hostnames.

## Checklist: every member-visible place an engine shows its own name

Status key: **applied** (seen in the harness), **proposed** (written, not applied), **gap** (not coverable by config).

### Feed engine (Mastodon 4.7.3)

| place | how covered | status |
|---|---|---|
| Page titles, `og:site_name`, `/api/v2/instance` title, `manifest.json` name | `Setting.site_title = "Agora"` | applied, seen: "About - Agora", manifest name "Agora" |
| Server short/extended description (replaces "Decentralized social media powered by Mastodon", `og:description`) | `site_short_description`, `site_extended_description` | applied |
| Favicon (16/32/48), Android/Apple touch icons, manifest icons | `SiteUpload` `favicon` + `app_icon` from the Agora icon | **proposed** with the logo (written, not yet re-run against the harness); the placeholder version was applied and seen |
| Link-preview image (`og:image`, instance thumbnail: mastodons-with-paper-plane art) | `SiteUpload` `thumbnail` = `agora-thumbnail-1200x630.png` | **proposed** with the logo; the placeholder version was applied and seen in `/api/v2/instance` |
| Logo wordmark: sign-in/sign-up/authorize pages (`header.logo-container`), web UI sidebar (`.navigation-panel__logo`), logged-out about page | css hides `svg.logo`, shows the Agora mark and the text "Agora" | **proposed** with the logo (css written, not screenshot); text-only version applied and seen |
| Footer group "Mastodon: About / Get the app / Keyboard shortcuts / View source code / version" | css hides the second footer section | applied, seen |
| "...one of the many independent Mastodon servers..." (about page, left), "Mastodon is the best way to keep up..." (logged-out sidebar), "Mastodon is free, open-source software, trademark..." (about footer), "powered by Mastodon" byline | css hides those elements (the strings are compiled into the web app) | applied, seen |
| Colours, fonts, radii (Agora Dusk, dark + light, member's explicit choice respected) | engine's own semantic `--color-*`, `--font-*`, `--radius-*` variables re-pointed at the tokens | applied, seen 2026-12-06 (dark, light, explicit light on dark system) |
| JetBrains Mono | `@font-face` to `/agora-brand/fonts/` on the feed origin (`edge/mastodon-brand.conf`) | applied in the test edge on :58191, seen; **proposed** for the harness edge and production Caddy (outside this folder) |
| Default avatar (engine mascot `missing.png`) | css hides it, neutral tile behind | applied, seen |
| Settings/admin sidebar logo image (`img.logo--icon`) and "Back to Mastodon" link | css hides the image (text wordmark instead) and swaps the link text to "Back to Agora" | applied, seen |
| Sidebar server name shows the web domain (e.g. "localhost") | it is the domain, not a setting | n/a: in production it is the Agora domain |
| Strings inside the logged-in web UI (settings help texts, onboarding, some tooltips, `<title>` of SVG logos, screen-reader text) that contain "Mastodon" | would need rewriting the compiled locale bundle; those files carry Subresource-Integrity hashes in the page, so a naive proxy rewrite breaks them | **handled in infra/engine-brand/** (see its README) (LIVE-031) |
| Emails sent by the engine (logo image `logo-header.png`, alt text, footer, subjects, bodies) | logo is a bundled PNG and the texts are locale strings; no setting. Mitigation: do not use engine email (members sign in through Agora SSO, Agora sends its own notices); leave engine SMTP unset | **handled in infra/engine-brand/** (see its README) (LIVE-032) |
| `/about` source-code link, "Get the app" and the fediverse/federation wording in public API docs and error pages | error pages and API docs are engine-owned | **handled in infra/engine-brand/** (see its README) (LIVE-031) |

### Chat engine (Zulip 11.6 in the harness; same templates in 12)

| place | how covered | status |
|---|---|---|
| Organization name (sidebar, `<title>`, login card, emails to members that carry the org name) and description | `PATCH /api/v1/realm` (`apply-chat.sh`) | applied, seen: name "Agora" |
| Organization icon (login card, sidebar) | `POST /api/v1/realm/icon` Agora icon, plus `POST /api/v1/realm/logo` (day, night) | **proposed** with the logo; the placeholder icon was applied and seen |
| Portico header logo (Zulip "Z" wordmark SVG on login, sign-up, reset, error pages) | edge css hides `.brand-logo`, shows the Agora mark and text "Agora" | applied in a test edge on :58192, seen; **proposed** for the real edge |
| `<title>` "Log in \| Zulip" / "Org - Zulip", `og:site_name`, `aria-label`/`alt` "Zulip", "Log in to Zulip" heading | edge `sub_filter` | applied in the test edge, seen |
| "Powered by Zulip" footer line, copyright line | edge css and `sub_filter` | applied in the test edge, seen |
| Favicon (`/static/images/favicon.svg|png`), `og:image` icon (`zulip-icon-128x128.png`) | edge serves the Agora favicon/icon at those paths (and `/favicon.ico`) | applied in the test edge (200, image/svg+xml); not screenshot-able |
| Colours, fonts, radii on the portico (login, sign-up, reset, first-login terms) | `agora-chat.css`, template classes | applied in the harness edge, seen 2026-12-06 (dark, light) |
| First-login page: "Welcome to Zulip", "this Zulip organization", newsletter opt-in | edge `sub_filter` (text, field rename) + css hides the checkbox row | applied, seen |
| Logged-in chat app (navbar, sidebars, inbox, message list, compose, popovers) | about 230 of Zulip's own `--color-*` properties re-pointed at the tokens | applied, seen 2026-12-06 (dark, light, explicit dark on light system). Best effort: settings overlays, modals, emoji picker, recent-view table and other less common views were not screenshot; anything still using an unmapped variable keeps Zulip's hue |
| Navbar organization logo slot (shows the Zulip wordmark until an org logo is uploaded) | edge serves a blank SVG at `/static/images/logo/zulip-org-logo.svg`, css shows the mark and text "Agora" | text version applied and seen; mark **proposed** |
| "Z" mark above the message list / loading screen | `--color-zulip-logo*` set to transparent | applied, seen |
| System-bot avatars (Welcome Bot, Notification Bot mascots) | edge serves the Agora icon for `/static/images/static_avatars/*.png` | applied, seen |
| JetBrains Mono | `/agora-brand/fonts/` from `dist-chat/fonts` | applied, seen |
| Default organization content created with the realm: a channel named "Zulip", Welcome Bot onboarding messages ("Zulip's messaging features") | data, not theme: rename/delete the channel and the onboarding messages through the admin API after realm creation (Agora's provisioning) | **gap** for config; data fix belongs in provisioning |
| Time-zone banner "...differs from your Zulip profile" and other in-app strings | compiled into the bundle | **handled in infra/engine-brand/** (see its README) (LIVE-033) |
| Strings inside the logged-in app and `/help/`, `/api/`, `/policies/` pages ("Zulip" in settings, onboarding, help center, "Zulip Cloud", footer links to zulip.com, GitHub, blog, social links) | compiled into the bundles and portico templates; the portico footer marketing block only shows on help/policy pages | **handled in infra/engine-brand/** (see its README) (LIVE-033, LIVE-034) |
| Emails: sender name defaults to "Zulip" (`send_email.py` `from_name`), `<title>Zulip</title>`, "Welcome to Zulip", digest and notification wording, "Zulip Team" | templates and `from_name` are code; no setting. Mitigation: keep engine email off (no SMTP in the harness, members come in through Agora SSO) | **handled in infra/engine-brand/** (see its README) (LIVE-032) |
| Desktop/mobile apps and push notifications naming Zulip | Agora's own Flutter app replaces the Zulip clients; push goes through Agora's bridge | n/a for members; **gap** if anyone installs a stock Zulip client (LIVE-035) |
| Anything an admin (not a member) sees: server settings pages, `manage.py` output, admin dashboards | out of scope: members cannot reach them | n/a |

## Sources

Mastodon: `Setting` / `Form::AdminSettings` (`site_title`, `site_short_description`, `site_extended_description`, `custom_css`, `theme`) and `SiteUpload` (`favicon`, `app_icon`, `thumbnail`, `mascot`) read from the 4.7.3 image in the harness (`/opt/mastodon/app/models`); admin docs: https://docs.joinmastodon.org/admin/config/ . Zulip: templates and `zerver/lib/send_email.py` read from the 11.6 image (`templates/zerver/portico-header.html`, `login.html`, `footer.html`, `meta_tags.html`, `emails/`); REST API docs for `PATCH /realm`, `POST /realm/icon`, `POST /realm/logo`: https://zulip.com/api/ . No web search was used; findings come from the running images.
