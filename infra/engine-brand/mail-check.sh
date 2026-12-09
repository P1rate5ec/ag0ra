#!/usr/bin/env bash
# Harness only: proves the engines' member-facing e-mails name Agora and never the engine. Both engines send to the
# throwaway mailpit of infra/live-local (nothing leaves the machine). Empties mailpit, makes each engine send its
# member e-mails through its own code and SMTP settings, then checks every captured message (From name, subject,
# text part, HTML text, image alt/src) for "zulip" / "mastodon" (case-insensitive). Exit code = failing messages.
# Needs check.sh to have run once (it creates the throwaway member "brandcheck" on both engines).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(cd "$HERE/../.." && pwd)"
MP="http://localhost:${LIVE_LOCAL_MAILPIT_PORT:-58025}"
ZEDGE="http://localhost:${LIVE_LOCAL_ZULIP_PORT:-58100}"
ZC="${ZULIP_CONTAINER:-agora-live-local-zulip-1}"; MC="${MASTODON_CONTAINER:-agora-live-local-mastodon-web-1}"
MEMBER="${CHECK_USER:-brandcheck}"; EMAIL="$MEMBER@agora-test.example"

curl -sf -X DELETE "$MP/api/v1/messages" >/dev/null
boot="$("$ROOT/infra/live-local/zulip/bootstrap.sh" "$ZC" 2>/dev/null)"
BOT="$(sed -n 's/^BOT_EMAIL=//p' <<<"$boot"):$(sed -n 's/^BOT_KEY=//p' <<<"$boot")"
z() { curl -s -u "$BOT" -H "Host: chat.localhost" "$@"; }

echo "== chat engine"
# a) "your new account details": what every member gets when Agora provisions their chat user (real API call)
new="mailcheck$(date +%s)@agora-test.example"
z -X POST "$ZEDGE/api/v1/users" --data-urlencode "email=$new" --data-urlencode "password=$(openssl rand -hex 16)" \
  --data-urlencode "full_name=Mail Check" | grep -q success && echo "TRIGGERED account_registered (new user $new)"
# b) password reset, new-login notice, missed-message notification
uid="$(z "$ZEDGE/api/v1/users/$EMAIL" | python3 -c 'import json,sys; print(json.load(sys.stdin)["user"]["user_id"])')"
mid="$(z -X POST "$ZEDGE/api/v1/messages" -d type=private --data-urlencode "to=[$uid]" \
  --data-urlencode "content=A direct message that should reach the member by e-mail." | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')"
sed -e "s/__MEMBER__/$EMAIL/" -e "s/__MESSAGE_ID__/$mid/" "$HERE/scripts/zulip_mail_trigger.py" \
  | docker exec -i -u zulip "$ZC" /home/zulip/deployments/current/manage.py shell 2>&1 | grep -E "^TRIGGERED|Error" || true
# c) deactivation notice (only sent when an admin asks for it; Agora's bridge does not), on the throwaway user
nid="$(z "$ZEDGE/api/v1/users/$new" | python3 -c 'import json,sys; print(json.load(sys.stdin)["user"]["user_id"])')"
z -X DELETE "$ZEDGE/api/v1/users/$nid" --data-urlencode "deactivation_notification_comment=" | grep -q success \
  && echo "TRIGGERED deactivate (admin-requested notice)"

echo "== feed engine"
docker cp "$HERE/scripts/mastodon_mail_trigger.rb" "$MC:/tmp/agora-mail-trigger.rb"
docker exec -e MEMBER="$MEMBER" "$MC" bin/rails runner /tmp/agora-mail-trigger.rb 2>/dev/null | grep -E "^(TRIGGERED|SKIPPED)"

echo "== waiting for the engines' mail queues (deferred senders, sidekiq)"
sleep "${MAIL_WAIT:-150}"  # the feed engine holds notification mails for 2 minutes
MP="$MP" SHOTS="${ENGINE_BRAND_SHOTS:-/mnt/project-files/agora-engine-brand}" node "$HERE/scripts/mail_shots.mjs" >/dev/null || echo "WARN: e-mail screenshots failed" >&2
MP="$MP" python3 "$HERE/scripts/mail_scan.py"
