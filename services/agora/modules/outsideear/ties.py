"""Arm's length: detectable ties between two people, and the named parties a requester wants excluded."""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core.models import GroupMember, User

PUBLIC_EMAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com", "proton.me",
                "protonmail.com", "live.com", "aol.com", "gmx.com", "example.org", "example.com"}


def email_domain(user: User | None) -> str:
    e = (user.email or "") if user else ""
    return e.rsplit("@", 1)[-1].lower() if "@" in e else ""


def institution_domain(user: User | None) -> str:
    d = email_domain(user)
    return "" if d in PUBLIC_EMAIL else d


def _same_org(a: str, b: str) -> bool:
    """dept.uni.edu and uni.edu count as the same institution."""
    if not a or not b:
        return False
    return a == b or a.endswith("." + b) or b.endswith("." + a)


class TieInfo:
    def __init__(self, db: Session):
        self.db = db
        self._cache: dict[str, dict[str, Any]] = {}

    def info(self, uid: str) -> dict[str, Any]:
        if uid in self._cache:
            return self._cache[uid]
        db = self.db
        user = db.get(User, uid)
        groups = set(db.execute(select(GroupMember.group_id).where(GroupMember.user_id == uid,
                                                                   GroupMember.left_at.is_(None))).scalars())
        keys: set[str] = set()
        dois: set[str] = set()
        try:
            from agora.modules.integrations import api as integ

            for w in integ.works_for(db, uid):
                keys.update(k.lower().replace("https://orcid.org/", "") for k in (w.get("coauthor_keys") or []))
                if w.get("doi"):
                    dois.add(w["doi"])
        except Exception:  # noqa: BLE001
            keys, dois = set(), set()
        try:
            from agora.modules.requests import api as req_api

            conns = set(req_api.connections_of(db, uid))
        except Exception:  # noqa: BLE001
            conns = set()
        out = {"groups": groups, "keys": keys, "dois": dois, "conns": conns,
               "orcid": (user.orcid or "").lower() if user else "", "domain": institution_domain(user)}
        self._cache[uid] = out
        return out

    def tied(self, a: str, b: str) -> bool:
        if a == b:
            return True
        x, y = self.info(a), self.info(b)
        return bool(
            x["groups"] & y["groups"]
            or b in x["conns"] or a in y["conns"]
            or x["dois"] & y["dois"]
            or (x["orcid"] and x["orcid"] in y["keys"]) or (y["orcid"] and y["orcid"] in x["keys"])
            or _same_org(x["domain"], y["domain"])
        )


def resolve_named(db: Session, parties: list[str]) -> tuple[set[str], set[str], set[str]]:
    """Named parties -> (user ids, institution domains, lower-case names). Matching is exact, never fuzzy-shown."""
    users: set[str] = set()
    domains: set[str] = set()
    names: set[str] = set()
    for raw in parties:
        p = raw.strip()
        if not p:
            continue
        low = p.lower()
        if "@" in low:
            users.update(db.execute(select(User.id).where(func.lower(User.email) == low)).scalars())
            d = low.rsplit("@", 1)[-1]
            if d not in PUBLIC_EMAIL:
                domains.add(d)
        elif re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", low):
            domains.add(low)
        else:
            names.add(low)
            users.update(db.execute(select(User.id).where(func.lower(User.display_name) == low)).scalars())
            if re.fullmatch(r"\d{4}-\d{4}-\d{4}-\d{3}[\dx]", low):
                users.update(db.execute(select(User.id).where(func.lower(User.orcid) == low)).scalars())
    return users, domains, names


def excluded(db: Session, ties: TieInfo, adviser_id: str, requester_id: str, named: tuple[set[str], set[str], set[str]]) -> bool:
    users, domains, names = named
    if ties.tied(adviser_id, requester_id):
        return True
    adviser = db.get(User, adviser_id)
    if adviser is not None and (adviser.display_name or "").strip().lower() in names:
        return True
    dom = ties.info(adviser_id)["domain"]
    if any(_same_org(dom, d) for d in domains):
        return True
    return any(ties.tied(adviser_id, u) for u in users)
