# Engine brand: members only ever see "Agora"

Rule (owner): no Zulip or Mastodon name, logo or mascot on any screen, e-mail or page a member can reach, and no logo
at all for now (plain text "Agora"). The chat engine (Zulip) and the feed engine (Mastodon) stay **unmodified upstream
images**: everything here is engine configuration, engine admin settings, files mounted read-only into the containers
(translation catalogs, e-mail templates/views), or rules in the edge proxy in front of them (CSS/JS injection, HTML
string rewrites, redirects, replacement images). No engine source file is patched.

Colours, fonts, favicons, the organization icon and the feed engine's custom CSS belong to the theme lane
(`infra/branding/`, read-only here); `apply.sh` calls its scripts so there is one entry point.

## Files

| path | what it does |
|---|---|
| `apply.sh` | Idempotent admin settings for both engines (below). Called by `scripts/live_local.sh` after bootstrap (`live_local.sh brand` runs it alone). Production: see "Production". |
| `scripts/zulip_apply.py` | Chat engine REST admin API as an owner: organization logo (day/night) = `assets/wordmark-*.png` (the word "Agora" as plain text, no mark); `send_welcome_emails=false`, `digest_emails_enabled=false`, `email_changes_disabled=true`, no communities-directory listing; new-member defaults without login/digest/marketing mails; renames channels/topics/descriptions that carry the engine name (every new organization gets a channel and a "welcome to Zulip!" topic). |
| `edge/chat-engine.conf` | nginx include for the chat edge (after `infra/branding/edge/zulip-brand.conf`): serves `static/` at `/agora-engine/`; sends `/help/*`, `/api` docs (not `/api/v1/`), `/integrations`, `/apps`, `/features`, `/policies`, `/new` and the other engine marketing paths to `static/help.html`; sends `/accounts/password/reset/` and `/accounts/find/` back to `/login/` (members use single sign-on; these send engine mail); drops the portico "Powered by" link; injects `chat.css` + `rewrite.js` into every HTML page. |
| `edge/feed-engine.conf` | nginx include for the feed edge: serves `static/`; answers the mascot artwork (`/packs/assets/elephant_*`, `mascot*`, `friends-*`, mailer logos), the error-page "oops" mascot and the default avatar/header (`/avatars|headers/*/missing.png`) with neutral files; fixes the error-page title/alt; injects `feed.css` + `rewrite.js`. |
| `edge/production.conf` | The production "engine edge" (nginx between Caddy and the engines; `chat` on :8081, `social` on :8082). Smoke-tested against the harness engines (titles, injection, redirects, avatar). |
| `static/rewrite.js` | Injected script: replaces the engine name with "Agora" in interface text the engines compile into their JavaScript bundles (no setting reaches them): text nodes, `document.title`, `alt`/`title`/`aria-label`/`placeholder`/tooltip attributes, via a `MutationObserver`. **Never touches members' content** (messages, posts, bios, display names, channel/topic names, anything being typed): see the `skip` selectors. Also turns the URL tooltip of links to the engine help center into "Agora help". |
| `static/chat.css`, `static/feed.css` | Hide engine-branded chrome no setting reaches: chat main/help menu entries to the engine's site, "About Zulip", the server-version line, the conversation/loader logos, the onboarding video; feed mascots and links to the engine's site/apps. |
| `SOURCE-NOTICE.txt` | AGPL-3.0 s.13 source offer for the feed engine (third-pass N20): names the exact upstream release and lists the files mounted over it. The feed edge serves it with `mastodon/` at `/agora-engine/source/`; the engine's "View source code" link (`SOURCE_BASE_URL`) and the web footer's "Source code" link lead to it via `app.<domain>/licences`. `feed.css` no longer hides the footer paragraph that holds that link. |
| `static/help.html` | Agora help page shown instead of the engine's help center / API docs. `blank.svg`: empty image. |
| `zulip/locale/en/LC_MESSAGES/django.{po,mo}` | English catalog for the chat engine: every server-side message naming the engine, translated to the same text naming Agora (portico pages, Welcome Bot and Notification Bot texts, server errors). Django picks it up through the engine's normal `LOCALE_PATHS`. The Welcome Bot's link to the (disabled) onboarding video is blanked here (the engine links "None" otherwise). |
| `zulip/emails/` | Full copy of `templates/zerver/emails` with the engine name and the e-mail artwork (engine logo, "swimming fish") removed, a few sentences fixed (`Acme Zulip` -> `Acme`, `Acme on Zulip:` -> `Acme:`, help links with the engine name in the path -> `/help/`, docs links removed). Mounted over the engine's folder. |
| `mastodon/zz-agora.en.yml` | English locale override for the feed engine: every string naming the engine (OAuth consent "Full access to your Agora account", settings, about page, e-mail subjects/bodies, "Agora hosted on ..."). Loaded after the engine's own files (Rails sorts the load path). |
| `mastodon/mailer.html.haml`, `mastodon/welcome.{html.haml,text.erb}` | Mailer layout without the engine logo (site title as text) and the welcome mail without the engine's app-store links and fediverse feature tour. |
| `build-overrides.sh` + `scripts/zulip_po.py`, `zulip_emails.py`, `mastodon_locale.rb`, `mastodon_mailer.py` | Regenerate everything under `zulip/` and `mastodon/` from the running engine images. |
| `check.sh` + `check.mjs` | Browser proof (below). `mail-check.sh` + `scripts/mail_*.{py,mjs}`, `zulip_mail_trigger.py`, `mastodon_mail_trigger.rb`: e-mail proof (below). |
| `assets/` | `wordmark-day.png` / `wordmark-night.png` (rendered by `scripts/wordmark.mjs`), `blank.png` (feed mascot upload). |

## How it is wired

- Harness (`infra/live-local/compose.yml`): `zulip-edge` mounts `edge/chat-engine.conf` + `static/` and includes it
  (`infra/live-local/zulip/nginx.conf`); `mastodon-edge` the same for the feed (`infra/live-local/mastodon/nginx.conf`,
  which now also sends `Accept-Encoding ""`); `zulip` mounts the catalog and e-mail templates and gets
  `SETTING_INSTALLATION_NAME=Agora`, `SETTING_NAVIGATION_TOUR_VIDEO_URL=None`, `WELCOME_EMAIL_SENDER` (via
  `ZULIP_CUSTOM_SETTINGS`) and mailpit as SMTP; `mastodon-web` and `mastodon-sidekiq` mount the locale file and mailer
  views and use mailpit; `mailpit` (axllent/mailpit) catches all engine mail (UI/API on 127.0.0.1:58025).
  `scripts/live_local.sh up` builds `infra/branding/dist-chat` first; `test` runs `apply.sh` after the bootstrap.
- Production (`infra/docker-compose.yml`, `infra/caddy/Caddyfile`): new `engine-edge` service (nginx,
  `edge/production.conf`); Caddy sends `chat.<domain>` to `engine-edge:8081` and `social.<domain>` (except streaming) to
  `engine-edge:8082`. Zulip gets the same three settings and the catalog mount; Mastodon web + sidekiq get the locale
  and mailer mounts. The Zulip e-mail template mount is **commented out** until regenerated for 12.3 (LIVE-073).
  Deploy order: `infra/branding/scripts/build-edge.sh`, `docker compose up`, then
  `ZULIP_URL=https://chat.<domain> ZULIP_HOST= ZULIP_EMAIL=<owner> ZULIP_API_KEY=<key> MASTODON_CONTAINER=<project>-mastodon-web-1 infra/engine-brand/apply.sh`.
- Engine mail (where it goes): in production both engines send **only** through the operator's own SMTP server from
  `.env` (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, sender `SMTP_FROM`). Chat engine: `SETTING_EMAIL_HOST`
  / `_PORT` / `_HOST_USER` / `SETTING_NOREPLY_EMAIL_ADDRESS` and `WELCOME_EMAIL_SENDER` from those values (before
  2026-12-06 it had no `SETTING_EMAIL_HOST`, so it dropped every mail, and the welcome sender was a `.localhost`
  address); feed engine: `SMTP_SERVER`/`SMTP_LOGIN`/`SMTP_FROM_ADDRESS`. `docker compose` refuses to start without
  `SMTP_HOST`/`SMTP_FROM`, so no engine falls back to a default or local relay. Which mails exist and that they name
  only Agora is in `mail-check.sh` (harness, mailpit); members never trigger password-reset or find-my-team mail (edge
  rules above). The harness never uses a real SMTP server.

## Proof (live-local harness)

- `infra/engine-brand/check.sh [before|after]` (optionally `CHECK_USER=<new name>` for a brand-new member): signs a
  Keycloak member into both engines (chat SSO through the "Agora" button; feed SSO on `social.localhost`) and walks:
  chat login, help, API docs, 404, first-login page, home, a channel, a DM, settings (profile, preferences,
  notifications), organization profile, a user profile, help/personal/main menus; feed sign-in, about (logged out and
  in), 404, home, OAuth consent, profile, preferences, profile settings, notification settings, explore, notifications.
  Fails on any visible text, title, image alt/src, aria-label, title, placeholder, svg `<use>` or CSS background that
  names an engine or points at engine artwork; an artwork URL passes only if the edge answers it with one of Agora's own
  neutral files (byte-compared). Screenshots at deviceScaleFactor 2 in `/mnt/project-files/agora-engine-brand/`.
- `infra/engine-brand/mail-check.sh`: empties mailpit, makes each engine send its member e-mails through its own code
  paths (chat: new-account details via the real provisioning API, password reset, new-login notice, missed-message
  notification, admin deactivation notice; feed: welcome, confirmation, password reset/changed, e-mail changed,
  suspicious sign-in, 2FA enabled, plus real follow and mention notifications through sidekiq), waits for the queues,
  then scans From name, subject, text, HTML text and image alt/src. Screenshots `mail-*.png` in the same folder.

## After an engine upgrade

1. Bring the new image up in the harness (the overrides stay mounted; `build-overrides.sh` reads pristine engine files
   from the image when the override is already mounted).
2. `infra/engine-brand/build-overrides.sh`, review `git diff infra/engine-brand/zulip infra/engine-brand/mastodon`.
   `mastodon_mailer.py` exits with an error when an upstream view changed shape: adapt its patterns, never keep a stale
   copy. Recreate the engine containers (Rails/Django read these files at boot).
3. Re-run `apply.sh`, `check.sh after`, `mail-check.sh`. New engine UI strings that name the engine are caught by
   `rewrite.js` automatically; new chrome (menu entries, logos) shows up as failures in `check.sh`: add a selector to
   `static/chat.css` / `feed.css`.
4. Files are rewritten in place on purpose: replacing a bind-mounted file or folder leaves a running container on the
   old (or deleted) inode.

## What still shows an engine name (and why)

- Chat: the sender name of the admin-requested deactivation notice is the engine's hard-coded default ("Zulip"); Agora's
  bridge never requests that notice. Other mails with no sender name (invitation reminder, registration confirmation,
  find-my-team) are unreachable for members (invitations unused, sign-up through Agora, path blocked at the edge).
- Chat: messages the Welcome Bot sent before the catalog was mounted keep their old text (harness only; production
  starts with the catalog). Lowercase host names in member-visible data, e.g. the harness bridge bot's e-mail
  `agora-bridge-bot@zulip.local` (harness bootstrap value; production uses `ZULIP_BOT_EMAIL`).
- Chat: non-English members see the engine's own translations of server pages and e-mails (the overrides are English);
  `rewrite.js` still renames the product word in the web app.
- Chat: the default Welcome Bot / Notification Bot avatars are the engine's generic robot drawings (no name, no logo).
- Both: the engines' stock desktop/mobile apps (LIVE-035), engine API JSON error texts, and anything only admins see.
- Without JavaScript the web apps do not run at all, so `rewrite.js` covers every rendered app screen; server-rendered
  pages are covered by the catalogs/locale files without JavaScript.
