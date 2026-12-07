# shellcheck shell=bash
# Bring-your-own licence helpers for agora-install (sourced; uses say/die/run/audit/setup_state from agora-install).
#
# Rules (from the 2026-12 field audit):
#  - A campus or company licence server is used only after a member records that their licence admin allows use
#    from this provider and country. Many campus licences forbid off-site or third-party servers even over a VPN.
#  - agora-install never builds a route to a licence server (no subnet router, ssh -L, socat or port forward).
#    The server must already be reachable the way the licence admin approved (their VPN, or their own tailnet node).
#  - Vendor sign-in (MATLAB online licensing, Wolfram ID, Ansys Gateway) is preferred over port@host where offered.
#  - No dongle passthrough. Never expose licence admin web UIs (RLM 5054, Sentinel 1947).
#  - Binaries a group owns under its own licence (VASP, Gaussian, Turbomole) are readable only by that group.

# Licence variables agora-install will write. Anything else is refused so a typo cannot clobber PATH and friends.
LICENCE_VARS="LM_LICENSE_FILE MLM_LICENSE_FILE LMCOMSOL_LICENSE_FILE ANSYSLMD_LICENSE_FILE ABAQUSLM_LICENSE_FILE \
LSFORCEHOST LSHOST LMX_LICENSE_PATH CDS_LIC_FILE RLM_LICENSE"

cmd_licence_server() {  # tool server --env VAR --admin-allows "provider, country"
  local id=${1:-} server=${2:-} f stmt kind
  if [ -z "$id" ] || [ -z "$server" ]; then die "usage: agora-install licence-server <tool> <port@host|host> --env VAR --admin-allows \"<provider>, <country>\""; fi
  is_tool "$id" || die "unknown tool: $id"
  if [ -z "$LICENCE_ENV" ] || [[ " $LICENCE_VARS " != *" $LICENCE_ENV "* ]]; then die "--env must be one of: $LICENCE_VARS"; fi
  [[ $server =~ ^([0-9]{1,5}@)?[A-Za-z0-9]([A-Za-z0-9.-]{0,252})$ ]] || die "server must look like 27000@licence.example.edu or licence.example.edu"
  [ -n "$ADMIN_ALLOWS" ] || die "first confirm with your licence admin, then pass --admin-allows \"<provider>, <country>\" (it is logged)"
  kind=$(workspace_kind)
  stmt="my licence admin allows use of the $id licence from $ADMIN_ALLOWS"
  setup_state
  f=$PROFILE_DIR/agora-licence-$id.sh
  # shellcheck disable=SC2016
  run licence bash -c 'install -d -m 0755 "$(dirname "$1")" && printf "# Set by agora-install licence-server (consent logged)\nexport %s=%q\n" "$2" "$3" > "$1"' _ "$f" "$LICENCE_ENV" "$server"
  audit licence_consent tool="$id" env="$LICENCE_ENV" server="$server" statement="$stmt" workspace="$kind"
  say "Recorded: \"$stmt\" (by ${SUDO_USER:-${USER:-root}}, logged)."
  say "Wrote $f. agora-install did not open any route: the server must already be reachable the way your admin approved."
  if [ "$kind" = rented ]; then say "Reminder: this is a server rented through Agora, in a data centre, not on campus."; fi
}

cmd_restrict() {  # path unix-group : make a group-licensed install readable only by that group
  local path=${1:-} grp=${2:-}
  if [ -z "$path" ] || [ -z "$grp" ]; then die "usage: agora-install restrict </opt/path> <unix-group>"; fi
  case "$(readlink -f "$path")" in /opt/?*) ;; *) die "only paths under /opt are changed" ;; esac
  [ -e "$path" ] || [ "$FAKE" = 1 ] || die "$path does not exist"
  getent group "$grp" >/dev/null || [ "$FAKE" = 1 ] || die "no such unix group: $grp"
  setup_state
  if [ "$FAKE" = 1 ]; then say "  + chgrp -R $grp $path; chmod -R o-rwx,g-w $path"; audit restrict path="$path" group="$grp"; return 0; fi
  run restrict chgrp -R "$grp" "$path"
  run restrict chmod -R o-rwx,g-w "$path"
  audit restrict path="$path" group="$grp"
  say "$path is now readable only by root and the $grp group (dirs and programs 750). Never share it across Agora groups."
}
