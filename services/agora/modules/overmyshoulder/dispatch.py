"""Instrument tags, availability in the helper's local time (zoneinfo, DST-safe) and helper ranking."""
from __future__ import annotations

import re
from datetime import datetime, time
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.models import User

from .models import Helper, HelpRequest, Ping

ALIASES = {
    "confocal microscope": "confocal", "confocal microscopy": "confocal", "lsm": "confocal",
    "rt-qpcr": "qpcr", "real-time pcr": "qpcr", "qrt-pcr": "qpcr",
    "facs": "flow-cytometry", "flow cytometer": "flow-cytometry", "flow cytometry": "flow-cytometry",
    "mass spec": "mass-spectrometry", "mass spectrometer": "mass-spectrometry", "lc-ms": "mass-spectrometry",
    "lc-ms/ms": "mass-spectrometry", "cryo-electron microscopy": "cryo-em", "cryoem": "cryo-em",
    "western": "western-blot", "western blotting": "western-blot", "nmr spectroscopy": "nmr",
    "patch clamp": "patch-clamp", "electrophysiology rig": "patch-clamp", "afm": "atomic-force-microscopy",
}


def normalise(tag: str) -> str:
    t = re.sub(r"\s+", " ", (tag or "").strip().lower())
    t = ALIASES.get(t, t)
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:80]


def tags_from(text: str) -> list[str]:
    """Comma/semicolon separated free text -> normalised tags (keeps model tags like 'zeiss-lsm-880')."""
    parts = [p for p in re.split(r"[,;\n]", text or "") if p.strip()]
    return list(dict.fromkeys(t for t in (normalise(p) for p in parts) if t))[:30]


def _tokens(tags: list[str]) -> set[str]:
    return {w for t in tags for w in t.split("-") if len(w) > 2}


def match_strength(request_tags: list[str], helper_tags: list[str]) -> float:
    if set(request_tags) & set(helper_tags):
        return 1.0
    rt, ht = _tokens(request_tags), _tokens(helper_tags)
    return len(rt & ht) / len(rt) * 0.8 if rt and rt & ht else 0.0


def _parse_hhmm(s: str) -> time:
    h, m = (s or "00:00").split(":")
    return time(int(h), int(m))


def in_window(windows: list[dict], tz: str, now: datetime) -> bool:
    try:
        local = now.astimezone(ZoneInfo(tz or "UTC"))
    except (ZoneInfoNotFoundError, ValueError):
        local = now
    t, dow = local.time(), local.weekday()
    for w in windows or []:
        days = w.get("days", list(range(7)))
        start, end = _parse_hhmm(w.get("start", "00:00")), _parse_hhmm(w.get("end", "23:59"))
        if start <= end:
            if dow in days and start <= t < end:
                return True
        elif (dow in days and t >= start) or ((dow - 1) % 7 in days and t < end):  # window crosses midnight
            return True
    return False


def is_available(h: Helper, now: datetime) -> tuple[bool, str]:
    until = h.on_call_until
    if until is not None:
        until = until if until.tzinfo else until.replace(tzinfo=now.tzinfo)
        if until > now:
            return True, "on_call"
    if in_window(h.windows, h.timezone, now):
        return True, "window"
    return False, ""


def _blocked(db: Session, user_id: str) -> set[str]:
    try:
        from agora.modules.moderation import api as mod

        return set(mod.blocked_ids(db, user_id))
    except Exception:  # noqa: BLE001
        return set()


def rank_helpers(db: Session, req: HelpRequest, now: datetime, limit: int = 3) -> list[dict[str, Any]]:
    """Next wave: instrument match, available now (on call or local window), shared language, not blocked or asked."""
    asked = set(db.execute(select(Ping.helper_id).where(Ping.request_id == req.id)).scalars())
    skip = asked | _blocked(db, req.requester_id) | {req.requester_id}
    rows = db.execute(select(Helper).where(Helper.active.is_(True))).scalars().all()
    ids = {h.user_id for h in rows}
    humans = set(db.execute(select(User.id).where(User.id.in_(ids), User.is_agent.is_(False), User.status == "active")).scalars()) if ids else set()
    langs = set(req.languages or [])
    out = []
    for h in rows:
        if h.user_id in skip or h.user_id not in humans:
            continue
        if langs and not langs & set(h.languages or []):
            continue
        strength = match_strength(req.instrument_tags, h.instruments)
        if strength <= 0:
            continue
        ok, why = is_available(h, now)
        if not ok:
            continue
        evidence = sum(int(v.get("n", 0)) for k, v in (h.evidence or {}).items() if k in req.instrument_tags)
        rating = (h.rating_sum / h.rating_count / 5) if h.rating_count else 0.6
        score = strength + (0.2 if why == "on_call" else 0) + min(evidence, 5) * 0.04 + 0.2 * rating - 0.15 * min(h.no_show_count, 4)
        out.append({"user_id": h.user_id, "score": round(score, 4), "availability": why, "evidence_works": evidence})
    out.sort(key=lambda r: (-r["score"], r["user_id"]))
    return out[:limit]


def evidence_for(db: Session, user_id: str, tags: list[str]) -> dict[str, Any]:
    """Imported works whose title/abstract mention the instrument (methods text when integrations provides it)."""
    try:
        from agora.modules.integrations import api as integ

        works = integ.works_for(db, user_id) or []
    except Exception:  # noqa: BLE001
        works = []
    out: dict[str, Any] = {}
    for t in tags:
        words = [w for w in t.split("-") if len(w) > 2]
        hits = [w.get("title", "") for w in works
                if words and all(x in f"{w.get('title', '')} {w.get('abstract', '') or ''} {w.get('methods', '') or ''}".lower() for x in words)]
        if hits:
            out[t] = {"n": len(hits), "titles": hits[:3]}
    return out
