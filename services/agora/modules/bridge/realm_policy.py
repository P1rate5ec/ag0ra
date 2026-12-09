"""Chat engine realm safety settings: applied by Agora, checked at start and every few minutes (audit C3).

Agora admits members from 13. Who may talk to whom in chat is decided by Agora (connect requests, blocks, contact
preferences, the teen rule in `requests/gate.py`), so the engine must not let members go around it. The engine's
realm is set so that:

- only administrators (the bridge bot is one) may START a direct-message conversation, and every DM must include an
  administrator (`direct_message_initiator_group`, `direct_message_permission_group`). Agora opens every DM through
  the bridge bot (`open_dm`: intro DMs, outreach, agents' private replies), so those keep working: members reply in
  conversations that already exist and include the bot;
- joining needs an invitation and only administrators may invite (`invite_required`, `can_invite_users_group`,
  `create_multiuse_invite_group`): members arrive only through Agora's sign-up (age check) and the Account module;
- no public web access, and only administrators create channels or add people to them (`enable_spectator_access`,
  `can_create_*_channel_group`, `can_add_subscribers_group`): Agora creates group channels through the bridge bot,
  which is subscribed to all of them, so the chat filter sees every channel message;
- the call button uses Jitsi through Agora's own `/meet/chat` page (signed links to Agora's Jitsi, meet module kind
  "chat"), never the engine's default public service or another provider (`video_chat_provider`,
  `jitsi_server_url`; third-pass audit N7), and server-side link previews stay off (`inline_url_embed_preview`, N21).

`check(chat)` reads the settings (`ChatBridge.realm_state`); `ensure(chat)` applies what is open, then checks again.
`startup_gate(role)` runs at API and worker start: in production it refuses to start while the realm is open
(`AGORA_CHAT_SAFETY_ENFORCE=warn` downgrades that to an error log, for the very first bootstrap only).
`job(db)` (worker, every 5 minutes) re-checks, re-applies and notifies staff on drift. Group-setting values follow
https://zulip.com/api/group-setting-values. CLI: `python -m agora.modules.bridge.realm_policy [--apply]`.
"""
from __future__ import annotations

import logging
import os
import sys
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy.orm import Session

log = logging.getLogger("agora.bridge.realm_policy")

ADMINS, OWNERS, NOBODY = "role:administrators", "role:owners", "role:nobody"
# group setting -> the system group Agora sets it to
GROUP_SETTINGS: dict[str, str] = {
    "direct_message_initiator_group": ADMINS,
    "direct_message_permission_group": ADMINS,
    "can_invite_users_group": ADMINS,
    "create_multiuse_invite_group": ADMINS,
    "can_create_web_public_channel_group": ADMINS,
    "can_create_public_channel_group": ADMINS,
    "can_create_private_channel_group": ADMINS,
    "can_add_subscribers_group": ADMINS,
}
# Server-side link previews make the engine fetch any URL a member posts (third-pass audit N21): kept off.
BOOL_SETTINGS: dict[str, bool] = {"invite_required": True, "enable_spectator_access": False,
                                  "inline_url_embed_preview": False}
JITSI_MEET_PROVIDER = 1  # Zulip's Realm.VIDEO_CHAT_PROVIDERS["jitsi_meet"]["id"]


def exact_settings() -> dict[str, Any]:
    """Settings with one exact value (third-pass audit N7). The call button must use Jitsi through Agora's own
    `/meet/chat` page (meet module, kind "chat": a signed link to Agora's Jitsi), never the engine's default public
    service or another provider: the organization's Jitsi URL is pinned, not left to the server-wide default."""
    from agora.core.meetings import web_url

    return {"video_chat_provider": JITSI_MEET_PROVIDER, "jitsi_server_url": f"{web_url()}/meet/chat"}


EXACT_KEYS = ["video_chat_provider", "jitsi_server_url"]
KEYS = [*GROUP_SETTINGS, *BOOL_SETTINGS, *EXACT_KEYS]
STATE_CURSOR = "chat_realm_policy"
JOB_SECONDS = 300


@dataclass
class PolicyResult:
    """`status`: ok | open | unreachable | not_applicable (no real chat engine). `problems` name open settings only
    (never ids or user data); `warnings` are functional issues (e.g. the bridge bot is not an administrator)."""
    status: str
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    applied: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status in ("ok", "not_applicable")

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "ok": self.ok}


def _groups(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {g["name"]: g for g in state.get("groups", [])}


def _safe_sets(state: dict[str, Any]) -> tuple[set[int], set[int]]:
    """(group ids that are safe as a setting value, user ids that are safe as direct members)."""
    by = _groups(state)
    safe_groups = {int(by[n]["id"]) for n in (ADMINS, OWNERS, NOBODY) if n in by}
    safe_users = {int(m) for n in (ADMINS, OWNERS) if n in by for m in by[n].get("members", [])}
    safe_users.add(int(state.get("bot_user_id") or 0))
    return safe_groups, safe_users


def value_is_safe(value: Any, safe_groups: set[int], safe_users: set[int]) -> bool:
    """A group-setting value is an integer group id or {direct_members, direct_subgroups}."""
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, int):
        return value in safe_groups
    if isinstance(value, dict):
        subs = {int(x) for x in value.get("direct_subgroups", [])}
        members = {int(x) for x in value.get("direct_members", [])}
        return subs <= safe_groups and members <= safe_users
    return False


def evaluate(state: dict[str, Any]) -> PolicyResult:
    safe_groups, safe_users = _safe_sets(state)
    settings = state.get("settings", {})
    problems = [k for k in GROUP_SETTINGS if not value_is_safe(settings.get(k), safe_groups, safe_users)]
    problems += [k for k, want in BOOL_SETTINGS.items() if settings.get(k) is not want]
    problems += [k for k, want in exact_settings().items() if _plain(settings.get(k)) != want]
    warnings = []
    by = _groups(state)
    if ADMINS not in by:
        problems.append("system group role:administrators not found")
    admin_members = {int(m) for n in (ADMINS, OWNERS) if n in by for m in by[n].get("members", [])}
    if int(state.get("bot_user_id") or 0) not in admin_members:
        warnings.append("the bridge bot is not a realm administrator: Agora's intro DMs would be refused")
    return PolicyResult("open" if problems else "ok", problems, warnings)


def _real_bridge(chat: Any) -> bool:
    from agora.core.bridge import FakeChatBridge

    return chat is not None and hasattr(chat, "realm_state") and not isinstance(chat, FakeChatBridge)


def check(chat: Any = None) -> PolicyResult:
    """Read the realm settings. Never raises: an unreachable engine is `unreachable`."""
    from agora.core.bridge import get_chat_bridge

    chat = chat if chat is not None else get_chat_bridge()
    if not hasattr(chat, "realm_state"):
        return PolicyResult("not_applicable")
    try:
        return evaluate(chat.realm_state(KEYS))
    except Exception as exc:  # noqa: BLE001 - reported, never raised
        return PolicyResult("unreachable", problems=[f"could not read the chat realm settings ({type(exc).__name__})"])


def _plain(value: Any) -> Any:
    """`jitsi_server_url` is a JSON-encoded string parameter on PATCH /realm (Zulip `Json[str]`), so it is sent
    JSON-quoted; a store that echoes what was sent (the test fake) holds the quoted form. Both mean the same URL."""
    import json

    if isinstance(value, str) and value.startswith('"'):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _changes(state: dict[str, Any], keys: list[str]) -> dict[str, Any]:
    import json

    by = _groups(state)
    exact = exact_settings()
    out: dict[str, Any] = {}
    for k in keys:
        if k in GROUP_SETTINGS and GROUP_SETTINGS[k] in by:
            out[k] = {"new": int(by[GROUP_SETTINGS[k]]["id"])}
        elif k in BOOL_SETTINGS:
            out[k] = BOOL_SETTINGS[k]
        elif k in exact:
            out[k] = json.dumps(exact[k]) if isinstance(exact[k], str) else exact[k]
    return out


def ensure(chat: Any = None) -> PolicyResult:
    """Idempotent bootstrap: apply every open setting, then check again. Settings already safe are not touched."""
    from agora.core.bridge import get_chat_bridge

    chat = chat if chat is not None else get_chat_bridge()
    first = check(chat)
    if first.status != "open" or not hasattr(chat, "update_realm"):
        return first
    state = chat.realm_state(KEYS)
    changes = _changes(state, [p for p in first.problems if p in KEYS])
    try:
        chat.update_realm(changes)
    except Exception as exc:  # noqa: BLE001
        # Servers that predate the {"new": ...} form take the bare group id.
        flat = {k: (v["new"] if isinstance(v, dict) else v) for k, v in changes.items()}
        try:
            chat.update_realm(flat)
        except Exception as exc2:  # noqa: BLE001
            log.error("could not apply chat realm settings (%s, %s)", type(exc).__name__, type(exc2).__name__)
    after = check(chat)
    after.applied = sorted(changes)
    return after


# ---- start gate and worker job
def enforce_mode() -> str:
    """`AGORA_CHAT_SAFETY_ENFORCE`: strict (default) refuses to start in production while the realm is open; warn logs."""
    return "warn" if os.environ.get("AGORA_CHAT_SAFETY_ENFORCE", "strict").strip().lower() == "warn" else "strict"


def auto_apply() -> bool:
    """`AGORA_ZULIP_REALM_APPLY` (default 1): start and worker apply open settings themselves; 0 = check only."""
    return os.environ.get("AGORA_ZULIP_REALM_APPLY", "1").strip() != "0"


class ChatRealmOpen(RuntimeError):
    pass


def startup_gate(role: str, chat: Any = None) -> PolicyResult:
    """API/worker start. Fakes are skipped (production already refuses a fake chat engine). An unreachable engine is
    logged, not fatal (the worker job keeps retrying and alerting); an OPEN realm is fatal in production."""
    from agora.core.bridge import get_chat_bridge
    from agora.core.config import get_settings

    chat = chat if chat is not None else get_chat_bridge()
    if not _real_bridge(chat):
        return PolicyResult("not_applicable")
    res = ensure(chat) if auto_apply() else check(chat)
    for w in res.warnings:
        log.error("chat safety (%s start): %s", role, w)
    if res.status == "unreachable":
        log.error("chat safety (%s start): chat engine unreachable; realm settings not verified", role)
    elif res.status == "open":
        msg = "chat engine realm is open (members could bypass Agora's DM rules): " + ", ".join(res.problems)
        if get_settings().is_production and enforce_mode() == "strict":
            raise ChatRealmOpen(msg + ". Fix: give AGORA_ZULIP_ADMIN_* an organization owner key so Agora can apply "
                                "them, or set them by hand (infra/zulip/README.md)")
        log.error("chat safety (%s start): %s", role, msg)
    return res


def job(db: Session) -> str:
    """Worker: every 5 minutes re-check, re-apply, and notify staff when the state changes (drift after an upgrade,
    engine unreachable, could not re-apply). The last state is kept in `bridge_cursors` (`chat_realm_policy`)."""
    from agora.core import events
    from agora.core.bridge import get_chat_bridge

    from .inbound import cursor

    chat = get_chat_bridge()
    if not _real_bridge(chat):
        return "not_applicable"
    first = check(chat)
    res = ensure(chat) if first.status == "open" and auto_apply() else first
    state = res.status if not (first.status == "open" and res.status == "ok") else "reapplied"
    row = cursor(db, STATE_CURSOR)
    previous, row.value = row.value, ("ok" if state == "reapplied" else state)
    db.flush()
    if state == "reapplied" or (state != "ok" and state != previous):
        _notify_staff(db, state, first.problems if state == "reapplied" else res.problems)
    events.publish(db, "bridge.chat_safety", {"status": state, "previous": previous or "none"})
    return state


_TITLES = {
    "reapplied": "Chat safety settings had been reset and were re-applied",
    "open": "Chat safety settings are OPEN and could not be re-applied",
    "unreachable": "Chat safety settings could not be checked (chat engine unreachable)",
}


def _notify_staff(db: Session, state: str, problems: list[str]) -> None:
    from sqlalchemy import select

    from agora.core.models import User
    from agora.core.notify import notify

    log.error("chat safety: %s (%s)", state, ", ".join(problems))
    admins = db.execute(select(User.id).where(User.is_admin.is_(True), User.status == "active",
                                              User.is_agent.is_(False))).scalars()
    for uid in admins:
        notify(db, uid, "chat_safety", _TITLES.get(state, "Chat safety settings changed"),
               "Settings: " + ", ".join(problems) if problems else "", {"status": state})


def main(argv: list[str] | None = None) -> int:
    """`python -m agora.modules.bridge.realm_policy [--apply]`: print the state; exit 1 unless it is ok."""
    import json

    args = sys.argv[1:] if argv is None else argv
    res = ensure() if "--apply" in args else check()
    print(json.dumps(res.as_dict(), indent=2))
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
