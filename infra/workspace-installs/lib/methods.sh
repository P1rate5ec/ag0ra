# shellcheck shell=bash
# agora-install: install methods and installed-checks. Sourced by agora-install; not run on its own.
# Every command that changes the machine goes through `run`, which prints it, logs it to the audit trail and
# skips it in --dry-run mode. Nothing here reads, writes or logs secrets.

OPT_ROOT=/opt/agora
NPM_PREFIX=$OPT_ROOT/npm
UV_TOOLS=$OPT_ROOT/uv/tools
UV_PY=$OPT_ROOT/uv/python
ENVS=$OPT_ROOT/envs
TOOLS_DIR=$OPT_ROOT/tools
KEYRINGS=/etc/apt/keyrings
APT_UPDATED=0

r() { jq -r --arg id "$1" ".tools[\$id].recipe$2 // empty" "$CATALOG"; }           # recipe field
rl() { jq -r --arg id "$1" ".tools[\$id].recipe$2 // [] | .[]" "$CATALOG"; }       # recipe list field

# ---- downloads with checksum pinning ---------------------------------------------------------------------------
# Pinned sha256 from the catalogue wins. Without one, --allow-unpinned trusts the first download and records its hash
# in pins.json; any later download with a different hash is refused (trust on first use, never silent change).
fetch_verified() {  # id url dest
  local id=$1 url=$2 dest=$3 want got pinned
  want=$(r "$id" .sha256)
  pinned=$(jq -r --arg id "$id" --arg u "$url" '.[$id][$u] // empty' "$PINS" 2>/dev/null || true)
  run "$id" curl -fsSL --proto '=https' --tlsv1.2 --retry 3 -o "$dest" "$url" || return 1
  [ "$DRY_RUN" = 1 ] && return 0
  got=$(sha256sum "$dest" | cut -d' ' -f1)
  if [ -n "$want" ]; then
    [ "$got" = "$want" ] || { say "  ! checksum mismatch for $url (got $got, want $want)"; audit checksum_mismatch tool="$id" url="$url" got="$got"; return 1; }
  elif [ -n "$pinned" ]; then
    [ "$got" = "$pinned" ] || { say "  ! $url changed since first use (got $got, pinned $pinned)"; audit checksum_mismatch tool="$id" url="$url" got="$got"; return 1; }
  else
    jq --arg id "$id" --arg u "$url" --arg h "$got" '.[$id][$u] = $h' "$PINS" > "$PINS.tmp" && mv "$PINS.tmp" "$PINS"
    audit pinned_on_first_use tool="$id" url="$url" sha256="$got"
  fi
  audit verified tool="$id" url="$url" sha256="$got"
}

apt_update_once() { [ "$APT_UPDATED" = 1 ] || { run apt apt-get update -q && APT_UPDATED=1; }; }

apt_install() {  # id pkgs...
  local id=$1; shift
  apt_update_once
  run "$id" env DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends "$@"
}

# ---- methods ---------------------------------------------------------------------------------------------------
m_apt() { mapfile -t P < <(rl "$1" .packages); apt_install "$1" "${P[@]}"; }

m_apt_repo() {
  local id=$1 key_url fpr got line tmp keyring=$KEYRINGS/agora-$1.gpg
  key_url=$(r "$id" .repo.key_url); fpr=$(r "$id" .repo.fingerprint); line=$(r "$id" .repo.line)
  tmp=$(mktemp -d)
  run "$id" curl -fsSL --proto '=https' -o "$tmp/key" "$key_url" || return 1
  if [ "$DRY_RUN" != 1 ]; then
    got=$(gpg --show-keys --with-colons "$tmp/key" 2>/dev/null | awk -F: '/^fpr/{print $10; exit}')
    if [ -n "$fpr" ]; then
      [ "$got" = "$fpr" ] || { say "  ! signing key fingerprint $got does not match the catalogue ($fpr)"; audit key_mismatch tool="$id" got="$got"; return 1; }
    else
      local pinned; pinned=$(jq -r --arg id "$id" '.[$id]["apt-key"] // empty' "$PINS")
      if [ -n "$pinned" ] && [ "$pinned" != "$got" ]; then say "  ! signing key changed since first use"; return 1; fi
      jq --arg id "$id" --arg h "$got" '.[$id]["apt-key"] = $h' "$PINS" > "$PINS.tmp" && mv "$PINS.tmp" "$PINS"
      audit pinned_on_first_use tool="$id" key_fingerprint="$got"
    fi
  fi
  run "$id" install -d -m 0755 "$KEYRINGS"
  run "$id" gpg --batch --yes --dearmor -o "$keyring" "$tmp/key"
  run "$id" bash -c "printf '%s\n' \"\$1\" > /etc/apt/sources.list.d/agora-$id.list" _ "$line"
  APT_UPDATED=0
  m_apt "$id"
  rm -rf "$tmp"
}

m_binary() {
  local id=$1 url fmt cache dest sha
  url=$(r "$id" .url); fmt=$(r "$id" .format)
  cache=$STATE_DIR/cache; run "$id" install -d -m 0755 "$cache"
  dest=$cache/$id-$(basename "$url")
  fetch_verified "$id" "$url" "$dest" || return 1
  case "$fmt" in
    deb) apt_update_once; run "$id" env DEBIAN_FRONTEND=noninteractive apt-get install -y -q "$dest" ;;
    tar)
      run "$id" rm -rf "$TOOLS_DIR/$id.new"
      run "$id" install -d -m 0755 "$TOOLS_DIR/$id.new"
      run "$id" tar -xf "$dest" -C "$TOOLS_DIR/$id.new"
      run "$id" rm -rf "$TOOLS_DIR/$id"
      run "$id" mv "$TOOLS_DIR/$id.new" "$TOOLS_DIR/$id"
      local name; while IFS=$'\t' read -r name path; do
        run "$id" ln -sfn "$TOOLS_DIR/$id/$path" "/usr/local/bin/$name"
      done < <(jq -r --arg id "$id" '.tools[$id].recipe.links // {} | to_entries[] | "\(.key)\t\(.value)"' "$CATALOG")
      ;;
    bin) run "$id" install -m 0755 "$dest" "/usr/local/bin/$id" ;;
    *) say "  ! unknown format $fmt"; return 1 ;;
  esac
  sha=$(r "$id" .sha256); mark_done "$id" "${sha:-$url}"
}

m_script() {
  local id=$1 url dest
  url=$(r "$id" .url); dest=$STATE_DIR/cache/$id-install.sh
  run "$id" install -d -m 0755 "$STATE_DIR/cache"
  fetch_verified "$id" "$url" "$dest" || return 1
  say "  installer saved at $dest (read it any time; its sha256 is in the audit log)"
  run "$id" sh "$dest" || return 1
  local sha; sha=$(r "$id" .sha256); mark_done "$id" "${sha:-$url}"
}

uv_env() { echo "UV_TOOL_DIR=$UV_TOOLS UV_TOOL_BIN_DIR=/usr/local/bin UV_PYTHON_INSTALL_DIR=$UV_PY UV_NO_PROGRESS=1"; }

m_uv_tool() {  # each package is its own isolated tool; "with" adds packages to the first tool's environment
  local id=$1 py p first=1; py=$(r "$id" .python); mapfile -t P < <(rl "$id" .packages); mapfile -t W < <(rl "$id" .with)
  for p in "${P[@]}"; do
    local args=(tool install --force); [ -n "$py" ] && args+=(--python "$py")
    args+=("$p"); if [ "$first" = 1 ]; then local w; for w in "${W[@]}"; do args+=(--with "$w"); done; fi; first=0
    # shellcheck disable=SC2046
    run "$id" env $(uv_env) uv "${args[@]}" || return 1
  done
}

m_uv_pip() {
  local id=$1 env py; env=$(r "$id" .env); py=$(r "$id" .python); mapfile -t P < <(rl "$id" .packages)
  if [ ! -x "$ENVS/$env/bin/python" ]; then
    # shellcheck disable=SC2046
    run "$id" env $(uv_env) uv venv --python "${py:-3.12}" "$ENVS/$env"
    write_profile "env-$env" "export PATH=\"\$PATH:$ENVS/$env/bin\""
  fi
  # shellcheck disable=SC2046
  run "$id" env $(uv_env) uv pip install --python "$ENVS/$env/bin/python" "${P[@]}"
}

m_pixi() {
  local id=$1 env dir; env=$(r "$id" .env); dir=$ENVS/$env-conda; mapfile -t P < <(rl "$id" .packages)
  if [ ! -f "$dir/pixi.toml" ]; then
    run "$id" install -d -m 0755 "$dir"
    run "$id" bash -c "printf '%s\n' '[workspace]' 'name = \"agora-$env\"' 'channels = [\"conda-forge\", \"bioconda\"]' 'platforms = [\"linux-64\"]' > '$dir/pixi.toml'"
    write_profile "conda-$env" "export PATH=\"\$PATH:$dir/.pixi/envs/default/bin\""
  fi
  run "$id" pixi add --manifest-path "$dir/pixi.toml" "${P[@]}"
  [ "$DRY_RUN" = 1 ] || audit lockfile tool="$id" sha256="$(sha256sum "$dir/pixi.lock" 2>/dev/null | cut -d' ' -f1)"
}

m_npm() {
  local id=$1 args=(install -g --prefix "$NPM_PREFIX" --no-fund --no-audit); mapfile -t P < <(rl "$id" .packages)
  [ "$(r "$id" .npm_scripts)" = true ] || args+=(--ignore-scripts)
  run "$id" npm "${args[@]}" "${P[@]}" || return 1
  [ "$DRY_RUN" = 1 ] && return 0
  local b; for b in "$NPM_PREFIX"/bin/*; do
    [ -e "/usr/local/bin/$(basename "$b")" ] || run "$id" ln -s "$b" "/usr/local/bin/$(basename "$b")"
  done
}

m_docker() {
  local id=$1 image digest; image=$(r "$id" .image)
  command -v docker >/dev/null || [ "$DRY_RUN" = 1 ] || { say "  ! needs Docker (part of every Agora workspace)"; return 1; }
  run "$id" docker pull -q "$image" || return 1
  [ "$DRY_RUN" = 1 ] && return 0
  digest=$(docker image inspect --format '{{index .RepoDigests 0}}' "$image" 2>/dev/null || true)
  audit image_pulled tool="$id" image="$image" digest="$digest"
  say "  pulled $image ($digest). It is not started: see the tool's page for its compose file, and publish ports on 127.0.0.1 only."
}

run_post() {
  local id=$1 line
  while IFS= read -r -d '' line; do run "$id" bash -c "$line" || return 1
  done < <(jq -j --arg id "$id" '.tools[$id].recipe.post // [] | .[] | (., "\u0000")' "$CATALOG")
}

mark_done() { run "$1" bash -c "install -d -m 0755 '$STATE_DIR/done' && printf '%s\n' '$2' > '$STATE_DIR/done/$1'"; }

# ---- installed checks ------------------------------------------------------------------------------------------
pkg_name() { local p=$1; p=${p%%\[*}; p=${p%%[=<>~]*}; echo "$p"; }
pkg_ver() { case $1 in *==*) echo "${1##*==}";; esac; }
npm_split() {  # sets N (name) and V (version or empty) for "pkg", "pkg@1.2", "@scope/pkg", "@scope/pkg@1.2"
  local p=$1 rest
  if [[ $p == @* ]]; then rest=${p:1}
    if [[ $rest == *@* ]]; then N="@${rest%@*}"; V=${rest##*@}; else N=$p; V=; fi
  elif [[ $p == *@* ]]; then N=${p%@*}; V=${p##*@}; else N=$p; V=; fi
}

is_installed() {  # id -> 0 installed (at the catalogue's pinned version), 1 not
  local id=$1 m chk; m=$(r "$id" .method); chk=$(r "$id" .check)
  if [ "$FAKE" = 1 ]; then grep -qx "$id" "$STATE_DIR/fake-installed" 2>/dev/null; return; fi
  if [ "$(r "$id" .reviewed)" = true ] && [ -n "$chk" ]; then timeout 20 bash -c "$chk" >/dev/null 2>&1; return; fi
  case "$m" in
    apt|apt-repo) local p; while read -r p; do dpkg-query -W -f='${Status}' "${p%%=*}" 2>/dev/null | grep -q 'ok installed' || return 1; done < <(rl "$id" .packages) ;;
    npm) local p; while read -r p; do npm_split "$p"
           jq -e --arg v "$V" '$v == "" or .version == $v' "$NPM_PREFIX/lib/node_modules/$N/package.json" >/dev/null 2>&1 || return 1
         done < <(rl "$id" .packages) ;;
    uv-tool) local p n v line list
             # shellcheck disable=SC2046
             list=$(env $(uv_env) uv tool list 2>/dev/null || true)
             while read -r p; do n=$(pkg_name "$p"); v=$(pkg_ver "$p"); line=$(grep "^$n v" <<<"$list" || true)
               [ -n "$line" ] && { [ -z "$v" ] || [ "$line" = "$n v$v" ]; } || return 1
             done < <(rl "$id" .packages) ;;
    uv-pip) local env p; env=$(r "$id" .env); [ -x "$ENVS/$env/bin/python" ] || return 1
            while read -r p; do "$ENVS/$env/bin/python" - "$(pkg_name "$p")" "$(pkg_ver "$p")" <<'PY' || return 1
import importlib.metadata as m, sys
try:
    v = m.version(sys.argv[1])
except m.PackageNotFoundError:
    sys.exit(1)
sys.exit(0 if not sys.argv[2] or v == sys.argv[2] else 1)
PY
            done < <(rl "$id" .packages) ;;
    pixi) local env p n; env=$(r "$id" .env)
          while read -r p; do n=${p##*::}; n=${n%%[=<>!]*}
            compgen -G "$ENVS/$env-conda/.pixi/envs/default/conda-meta/$n-[0-9]*.json" >/dev/null || return 1
          done < <(rl "$id" .packages) ;;
    docker) docker image inspect "$(r "$id" .image)" >/dev/null 2>&1 ;;
    binary|script) local want; want=$(r "$id" .sha256); [ -n "$want" ] || want=$(r "$id" .url)
                   [ "$(cat "$STATE_DIR/done/$id" 2>/dev/null)" = "$want" ] ;;
    guided) [ -n "$chk" ] && timeout 10 bash -c "$chk" >/dev/null 2>&1 ;;
    *) return 1 ;;
  esac
}

install_tool() {  # id: run the method, then the reviewed post steps
  local id=$1 m; m=$(r "$id" .method)
  if [ "$FAKE" = 1 ]; then
    printf '%s %s\n' "$id" "$m" >> "$STATE_DIR/fake-commands.log"
    [ -n "${AGORA_FAKE_FAIL:-}" ] && [ "$AGORA_FAKE_FAIL" = "$id" ] && return 1
    echo "$id" >> "$STATE_DIR/fake-installed"; return 0
  fi
  case "$m" in
    apt) m_apt "$id" ;; apt-repo) m_apt_repo "$id" ;; binary) m_binary "$id" ;; script) m_script "$id" ;;
    uv-tool) m_uv_tool "$id" ;; uv-pip) m_uv_pip "$id" ;; pixi) m_pixi "$id" ;; npm) m_npm "$id" ;;
    docker) m_docker "$id" ;; *) return 1 ;;
  esac || return 1
  run_post "$id"
}
