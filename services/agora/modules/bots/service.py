"""Bot registry, installs, command dispatch and the scheduled-tick entry point."""
from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core import groups as core
from agora.core.bridge import get_chat_bridge
from agora.core.errors import Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import User

from . import crypto, webhook
from .builtin import BUILTINS, BuiltinBot, by_command
from .builtin.base import Ctx
from .mentions import addressed_bot
from .models import Bot, BotCall, BotInstall
from .posting import post_as_bot

MAX_BOTS_PER_OWNER = 5
MAX_INSTALLS_PER_GROUP = 10
RESERVED_HANDLES = {b.handle for b in BUILTINS.values()} | {"all", "everyone", "channel", "here", "admin", "agora"}
_CMD = re.compile(r"^/([a-z0-9_-]{1,32})(?:\s+(.*))?$", re.IGNORECASE | re.DOTALL)


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9_-]+", "", name.lower().replace(" ", "-"))[:40]
    return s if len(s) >= 2 else "bot"


def ensure_builtins(db: Session) -> list[Bot]:
    out = []
    for b in BUILTINS.values():
        row = db.execute(select(Bot).where(Bot.builtin_key == b.key)).scalar_one_or_none()
        if row is None:
            z = get_chat_bridge().create_bot(None, b.name, b.handle)
            row = Bot(owner_user_id=None, name=b.name, handle=b.handle, description=b.description, kind="builtin",
                      builtin_key=b.key, zulip_bot_user_id=z["user_id"], zulip_bot_email=z["email"],
                      api_key_enc=crypto.encrypt(z["api_key"]), is_public=True, commands=list(b.commands))
            db.add(row)
            db.flush()
        out.append(row)
    return out


def public_view(bot: Bot, with_secret: str | None = None) -> dict[str, Any]:
    d = {"id": bot.id, "name": bot.name, "handle": bot.handle, "description": bot.description, "kind": bot.kind,
         "label": "Agora built-in bot" if bot.kind == "builtin" else "Third-party bot (not run by Agora)",
         "commands": bot.commands or [], "is_public": bot.is_public, "status": bot.status}
    if with_secret:
        d["webhook_secret"] = with_secret  # shown once
    return d


def register_bot(db: Session, owner_id: str, name: str, webhook_url: str, description: str = "",
                 commands: list[str] | None = None, is_public: bool = False) -> tuple[Bot, str]:
    owner = db.get(User, owner_id)
    if owner is None or owner.is_agent:
        raise Forbidden("only humans can register bots")
    count = db.execute(select(func.count()).select_from(Bot).where(Bot.owner_user_id == owner_id, Bot.status == "active")).scalar() or 0
    if count >= MAX_BOTS_PER_OWNER:
        raise Conflict(f"at most {MAX_BOTS_PER_OWNER} bots per person")
    webhook.validate_webhook_url(webhook_url)
    handle = _slug(name)
    if handle in RESERVED_HANDLES or db.execute(select(Bot.id).where(Bot.handle == handle)).first():
        raise Conflict("that bot name is taken")
    cmds = [c.lower().lstrip("/") for c in (commands or []) if re.fullmatch(r"[a-z0-9_-]{1,32}", c.lower().lstrip("/"))][:10]
    reserved = {c for b in BUILTINS.values() for c in b.commands}
    if reserved & set(cmds):
        raise Conflict("a command name is reserved by a built-in bot")
    z = get_chat_bridge().create_bot(owner.zulip_user_id, name, handle)
    secret = secrets.token_urlsafe(32)
    bot = Bot(owner_user_id=owner_id, name=name[:100], handle=handle, description=description[:500], kind="third_party",
              zulip_bot_user_id=z["user_id"], zulip_bot_email=z["email"], api_key_enc=crypto.encrypt(z["api_key"]),
              webhook_url=webhook_url, webhook_secret_enc=crypto.encrypt(secret), commands=cmds, is_public=is_public)
    db.add(bot)
    db.flush()
    events.publish(db, "bots.registered", {"bot_id": bot.id, "owner_id": owner_id})
    return bot, secret


def owned_bot(db: Session, bot_id: str, owner_id: str) -> Bot:
    bot = db.get(Bot, bot_id)
    if bot is None or bot.owner_user_id != owner_id:
        raise NotFound("bot not found")
    return bot


def update_bot(db: Session, bot: Bot, **kw: Any) -> Bot:
    if kw.get("webhook_url"):
        bot.webhook_url = webhook.validate_webhook_url(kw["webhook_url"])
    for f in ("description", "is_public"):
        if kw.get(f) is not None:
            setattr(bot, f, kw[f])
    if kw.get("status") in ("active", "disabled"):
        bot.status = kw["status"]
    return bot


def rotate_secret(db: Session, bot: Bot) -> str:
    secret = secrets.token_urlsafe(32)
    bot.webhook_secret_enc = crypto.encrypt(secret)
    return secret


def delete_bot(db: Session, bot: Bot) -> None:
    bot.status = "disabled"
    for i in db.execute(select(BotInstall).where(BotInstall.bot_id == bot.id)).scalars():
        db.delete(i)
    events.publish(db, "bots.removed", {"bot_id": bot.id})


def directory(db: Session) -> list[dict[str, Any]]:
    ensure_builtins(db)
    rows = db.execute(select(Bot).where(Bot.is_public.is_(True), Bot.status == "active").order_by(Bot.kind, Bot.name)).scalars()
    return [public_view(b) for b in rows]


def install(db: Session, group_id: str, admin_id: str, bot_id: str | None, builtin_key: str | None, config: dict[str, Any]) -> BotInstall:
    core.require_group_admin(db, group_id, admin_id)
    group = core.get_group(db, group_id)
    if group.status == "archived":
        raise Conflict("group is archived")
    ensure_builtins(db)
    if builtin_key:
        bot = db.execute(select(Bot).where(Bot.builtin_key == builtin_key)).scalar_one_or_none()
    else:
        bot = db.get(Bot, bot_id or "")
    if bot is None or bot.status != "active":
        raise NotFound("bot not found")
    if bot.kind == "third_party":
        if group.ai_policy == "humans_only":
            raise Forbidden("this group is humans-only: third-party bots may be AI")
        if not (bot.is_public or (bot.owner_user_id and core.is_member(db, group_id, bot.owner_user_id))):
            raise NotFound("bot not found")  # private bots can only be added to groups their owner is in
        try:
            from agora.modules.moderation.api import is_blocked

            if bot.owner_user_id and is_blocked(db, admin_id, bot.owner_user_id):
                raise NotFound("bot not found")
        except ImportError:
            pass
    if db.execute(select(BotInstall.id).where(BotInstall.group_id == group_id, BotInstall.bot_id == bot.id)).first():
        raise Conflict("already installed")
    n = db.execute(select(func.count()).select_from(BotInstall).where(BotInstall.group_id == group_id)).scalar() or 0
    if n >= MAX_INSTALLS_PER_GROUP:
        raise Conflict("too many bots in this group")
    clean = {k: v for k, v in (config or {}).items() if k in ("topic", "topics", "receive_all", "interval_seconds")}
    if "interval_seconds" in clean:
        clean["interval_seconds"] = max(300, int(clean["interval_seconds"]))
    inst = BotInstall(group_id=group_id, bot_id=bot.id, installed_by=admin_id, config=clean)
    db.add(inst)
    db.flush()
    events.publish(db, "bots.installed", {"group_id": group_id, "bot_id": bot.id, "installed_by": admin_id})
    return inst


def uninstall(db: Session, group_id: str, admin_id: str, bot_id: str) -> None:
    core.require_group_admin(db, group_id, admin_id)
    inst = db.execute(select(BotInstall).where(BotInstall.group_id == group_id, BotInstall.bot_id == bot_id)).scalar_one_or_none()
    if inst is None:
        raise NotFound("bot not installed")
    db.delete(inst)
    events.publish(db, "bots.uninstalled", {"group_id": group_id, "bot_id": bot_id})


def group_installs(db: Session, group_id: str) -> list[tuple[BotInstall, Bot]]:
    rows = db.execute(select(BotInstall, Bot).join(Bot, Bot.id == BotInstall.bot_id)
                      .where(BotInstall.group_id == group_id, Bot.status == "active")).all()
    return [(i, b) for i, b in rows]


# ---- dispatch -------------------------------------------------------------------------------------------------

def _resolve_group(db: Session, payload: dict[str, Any]):
    from agora.core.models import Group

    if payload.get("group_id"):
        return db.get(Group, payload["group_id"])
    if payload.get("channel_id"):
        return db.execute(select(Group).where(Group.zulip_channel_id == str(payload["channel_id"]))).scalars().first()
    return None


def _rate_ok(db: Session, bot: Bot, group_id: str, now: datetime) -> bool:
    n = db.execute(select(func.count()).select_from(BotCall).where(
        BotCall.bot_id == bot.id, BotCall.group_id == group_id, BotCall.at > now - timedelta(minutes=1))).scalar() or 0
    return n < bot.rate_limit_per_min


def _call_third_party(db: Session, bot: Bot, group, sender: User, payload: dict[str, Any], command: str | None,
                      args: str, now: datetime) -> None:
    if not bot.webhook_url or not bot.webhook_secret_enc or not _rate_ok(db, bot, group.id, now):
        return
    if agents_paused(db):  # third-pass N15: third-party bot webhooks stop with the "agents" kill switch
        return
    db.add(BotCall(bot_id=bot.id, group_id=group.id, at=now))
    body = {"version": 1, "bot": {"id": bot.id, "handle": bot.handle},
            "group": {"id": group.id, "name": group.name, "ai_policy": group.ai_policy},
            "message": {"id": payload.get("message_id"), "topic": payload.get("topic"),
                        "text": (payload.get("text") or "")[:4000],
                        "sender": {"id": sender.id, "display_name": sender.display_name}},
            "command": command, "args": args[:4000], "sent_at": now.isoformat()}
    reply = webhook.deliver(webhook.get_webhook_client(), bot.webhook_url, crypto.decrypt(bot.webhook_secret_enc), body)
    text = reply.get("reply") if reply else None
    if isinstance(text, str) and text.strip():
        post_as_bot(db, bot, group.id, payload.get("topic") or "general", text)


def _run_builtin(db: Session, impl: BuiltinBot, bot: Bot, inst: BotInstall, group_id: str, sender_id: str,
                 payload: dict[str, Any], command: str, args: str, now: datetime) -> None:
    ctx = Ctx(db=db, group_id=group_id, user_id=sender_id, topic=payload.get("topic") or "general", args=args, install=inst, now=now)
    reply = impl.handle_command(command, ctx)
    if reply:
        post_as_bot(db, bot, group_id, ctx.topic, reply)


def agents_paused(db: Session) -> bool:
    """Operator kill switch "agents" (tripwire): no message leaves for a third-party bot while it is on."""
    try:
        from agora.modules.tripwire import api as tw
    except ImportError:
        return False
    return bool(tw.switch_on(db, "agents"))


def dispatch(db: Session, payload: dict[str, Any], now: datetime | None = None) -> bool:
    """Route one chat.message to the installed bot it addresses. Returns True if a bot was invoked."""
    now = now or utcnow()
    text = (payload.get("text") or "").strip()
    group = _resolve_group(db, payload)
    sender = db.get(User, payload.get("user_id") or "")
    if not text or group is None or sender is None or sender.is_agent or group.status == "archived":
        return False  # agents never trigger bots: prevents bot/agent loops
    if not core.is_member(db, group.id, sender.id):
        return False
    installs = group_installs(db, group.id)
    if not installs:
        return False
    target: tuple[BotInstall, Bot] | None = None
    command: str | None = None
    args = text
    via_mention = False
    if text.startswith("@"):
        hit_bot = addressed_bot(text, [b for _i, b in installs])
        target = next(((i, b) for i, b in installs if hit_bot and b.id == hit_bot[0].id), None)
        via_mention = True
        args = hit_bot[1] if hit_bot else ""
        command = args.split(None, 1)[0].lower().lstrip("/") if args and target and target[1].kind == "third_party" else None
    elif (m := _CMD.match(text)):
        command, args = m.group(1).lower(), (m.group(2) or "").strip()
        impl = by_command(command)
        target = next(((i, b) for i, b in installs if (impl and b.builtin_key == impl.key)
                       or (b.kind == "third_party" and command in (b.commands or []))), None)
    if target:
        inst, bot = target
        if bot.kind == "builtin":
            impl = BUILTINS[bot.builtin_key or ""]
            _run_builtin(db, impl, bot, inst, group.id, sender.id, payload, impl.commands[0] if via_mention else command or impl.commands[0], args, now)
        else:
            _call_third_party(db, bot, group, sender, payload, command, args, now)
        return True
    hit = False
    for inst, bot in installs:  # opt-in "receive all messages" bots
        if bot.kind == "third_party" and inst.config.get("receive_all") and group.ai_policy != "humans_only":
            _call_third_party(db, bot, group, sender, payload, None, text, now)
            hit = True
    return hit


def run_due_ticks(db: Session, now: datetime | None = None) -> int:
    """Job entry point: run scheduled work of every built-in bot. Returns the number of posts made."""
    now = now or utcnow()
    ensure_builtins(db)
    return sum(b.tick(db, now) for b in BUILTINS.values())
