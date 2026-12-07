#!/usr/bin/env bash
# Regenerates the engines' text overrides from the running engine images (run after every engine upgrade, then commit):
#   zulip/locale/en/LC_MESSAGES/django.{po,mo}  English catalog naming Agora (server pages, Welcome Bot, e-mails)
#   zulip/emails/                               copy of templates/zerver/emails with the name and artwork removed
#   mastodon/zz-agora.en.yml                    English locale override naming Agora (pages, consent, e-mails)
#   mastodon/mailer.html.haml                   mailer layout without the engine logo/name
#   mastodon/welcome.{html.haml,text.erb}       welcome e-mail without the engine's app links and feature tour
# Mounted read-only into the UNMODIFIED engine containers (infra/live-local/compose.yml, infra/docker-compose.yml).
# Usage: build-overrides.sh [zulip-container] [mastodon-container]   (defaults: the live-local harness containers)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ZC="${1:-agora-live-local-zulip-1}"; MC="${2:-agora-live-local-mastodon-web-1}"
ZD=/home/zulip/deployments/current

# Chat engine. The emails dir is copied from a path that is NOT overridden (the image copy under deployments/<id>):
# resolve `current` first, and if the override is already mounted read the pristine files from the image layer.
real="$(docker exec "$ZC" readlink -f "$ZD")"
mkdir -p "$HERE/zulip/locale/en/LC_MESSAGES"
docker exec "$ZC" cat "$real/locale/de/LC_MESSAGES/django.po" | python3 "$HERE/scripts/zulip_po.py" > "$HERE/zulip/locale/en/LC_MESSAGES/django.po"
docker exec -i "$ZC" msgfmt -o - - < "$HERE/zulip/locale/en/LC_MESSAGES/django.po" > "$HERE/zulip/locale/en/LC_MESSAGES/django.mo"
if docker exec "$ZC" sh -c "grep -qs ' $real/templates/zerver/emails ' /proc/mounts"; then
  echo "note: e-mail override already mounted in $ZC; reading pristine templates from its image" >&2
  img="$(docker inspect -f '{{.Config.Image}}' "$ZC")"
  src_cmd=(docker run --rm --entrypoint tar "$img" -C "$real/templates/zerver/emails" -cf - .)
else
  src_cmd=(docker exec "$ZC" tar -C "$real/templates/zerver/emails" -cf - .)
fi
# Empty the folder but keep it (and every file is rewritten in place): a running container's bind mount keeps pointing
# at the old inode if the folder or a mounted file is replaced, so engines would silently serve stale/empty templates.
mkdir -p "$HERE/zulip/emails"; find "$HERE/zulip/emails" -mindepth 1 -delete
"${src_cmd[@]}" | tar -C "$HERE/zulip/emails" -xf -
python3 "$HERE/scripts/zulip_emails.py" "$HERE/zulip/emails"
docker exec "$ZC" cat "$real/version.py" 2>/dev/null | grep -m1 '^ZULIP_VERSION = ' > "$HERE/zulip/VERSION" || true

# Feed engine. Files are written in place (`cat >`), never replaced, for the same bind-mount reason.
mkdir -p "$HERE/mastodon"
upstream() {  # pristine engine file, even when the override is already mounted over it in the running container
  if docker exec "$MC" sh -c "grep -qs ' $1 ' /proc/mounts"; then
    docker run --rm --entrypoint cat "$(docker inspect -f '{{.Config.Image}}' "$MC")" "$1"
  else
    docker exec "$MC" cat "$1"
  fi
}
docker cp "$HERE/scripts/mastodon_locale.rb" "$MC:/tmp/agora-locale.rb"
yml="$(docker exec "$MC" bin/rails runner /tmp/agora-locale.rb)"
printf '%s\n' "$yml" > "$HERE/mastodon/zz-agora.en.yml"
V=/opt/mastodon/app/views
out="$(upstream $V/layouts/mailer.html.haml | python3 "$HERE/scripts/mastodon_mailer.py" layout)"
printf '%s\n' "$out" > "$HERE/mastodon/mailer.html.haml"
out="$(upstream $V/user_mailer/welcome.html.haml | python3 "$HERE/scripts/mastodon_mailer.py" welcome_html)"
printf '%s\n' "$out" > "$HERE/mastodon/welcome.html.haml"
out="$(upstream $V/user_mailer/welcome.text.erb | python3 "$HERE/scripts/mastodon_mailer.py" welcome_text)"
printf '%s\n' "$out" > "$HERE/mastodon/welcome.text.erb"
echo "overrides rebuilt in $HERE/{zulip,mastodon}"
