#!/usr/bin/env bash
# agora-install-bootstrap: first-boot step for the tool bundles the group picked when it created this workspace.
# Reads /etc/agora/installs.json (plain data), downloads agora-install's catalogue from Agora, refuses it unless its
# SHA-256 matches the pin written at creation, then runs `agora-install apply --yes <bundles> <tools>`.
# Nothing is sent to Agora except the download request itself. Safe to re-run: agora-install skips what is installed.
set -euo pipefail
CONF=${AGORA_INSTALLS_CONF:-/etc/agora/installs.json}
CAT=${AGORA_INSTALL_CATALOG:-/usr/local/share/agora-install/catalog.json}
AI=${AGORA_INSTALL_BIN:-/usr/local/sbin/agora-install}
[ -f "$CONF" ] || { echo "agora-install-bootstrap: no $CONF, nothing to do"; exit 0; }
url=$(jq -r '.catalog_url // ""' "$CONF")
sha=$(jq -r '.catalog_sha256 // ""' "$CONF")
[ -n "$url" ] && [ -n "$sha" ] || { echo "agora-install-bootstrap: no catalogue pin in $CONF"; exit 1; }
case "$url" in
  https://*) proto='=https' ;;
  http://*) [ "$(jq -r '.allow_http // false' "$CONF")" = true ] || { echo "refusing non-HTTPS catalogue URL"; exit 1; }
            proto='=http' ;;
  *) echo "agora-install-bootstrap: bad catalogue URL"; exit 1 ;;
esac
if [ -f "$CAT" ] && printf '%s  %s\n' "$sha" "$CAT" | sha256sum -c --quiet >/dev/null 2>&1; then
  echo "catalogue already present and matches its pin"
else
  tmp=$(mktemp)
  trap 'rm -f "$tmp"' EXIT
  curl -fsSL --proto "$proto" --retry 6 --retry-delay 10 --retry-all-errors --max-time 300 -o "$tmp" "$url"
  if ! printf '%s  %s\n' "$sha" "$tmp" | sha256sum -c --quiet >/dev/null 2>&1; then
    echo "agora-install-bootstrap: catalogue checksum does not match the pin; installing nothing." >&2
    echo "An admin can fetch a current catalogue and run agora-install by hand." >&2
    exit 1
  fi
  install -D -m 0644 "$tmp" "$CAT"
fi
args=(apply --yes)
tiers=$(jq -r '(.tiers // ["open"]) | join(",")' "$CONF")
[ "$tiers" = open ] || args+=(--tiers "$tiers")
[ "$(jq -r '.with_optional // false' "$CONF")" = true ] && args+=(--with-optional)
mapfile -t names < <(jq -r '(.bundles // []) + (.tools // []) | .[]' "$CONF")
if [ "${#names[@]}" -eq 0 ]; then
  echo "No bundles chosen. List them with: agora-install list"
  exit 0
fi
echo "+ agora-install ${args[*]} ${names[*]}"
exec "$AI" "${args[@]}" "${names[@]}"
