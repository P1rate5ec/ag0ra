"""Build the timeline: evidence Agora already holds for a group. Every source is lazily imported and optional.

Item: {"ref": "T1", "id": stable id, "at": ISO time, "kind", "label", "who", "owner_id", "source", "private"}.
Texts in `label` come from users and are UNTRUSTED. Private evidence (vault entries, dead ends) is included only
when its owner opted in for this group (`MakingofOptIn`); vault entries contribute their timestamp, never content.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.models import EventLog, User

from .models import MakingofOptIn

MILESTONE_EVENTS = ("group.created", "publishing.preprint_posted", "publishing.review_submitted")


def _name(db: Session, user_id: str | None, cache: dict[str, str]) -> str | None:
    if not user_id:
        return None
    if user_id not in cache:
        u = db.get(User, user_id)
        cache[user_id] = (u.display_name if u else "") or "a member"
    return cache[user_id]


def _item(id_: str, at: Any, kind: str, label: str, source: str, owner_id: str | None = None, who: str | None = None,
          private: bool = False) -> dict[str, Any]:
    return {"id": id_, "at": at.isoformat() if hasattr(at, "isoformat") else str(at), "kind": kind, "label": label[:400],
            "who": who, "owner_id": owner_id, "source": source, "private": private}


def _seal_at(db: Session, seal_id: str | None) -> str | None:
    if not seal_id:
        return None
    from agora.modules.seal import api as seal_api

    s = seal_api.get_seal(db, seal_id)
    return ((s or {}).get("timestamp") or {}).get("at")


def collect(db: Session, group_id: str, requester_id: str, manuscript_id: str | None = None,
            subject_id: str | None = None) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Returns (items sorted by time with refs T1..Tn, per-source status)."""
    items: list[dict[str, Any]] = []
    status: dict[str, str] = {}
    names: dict[str, str] = {}
    hashes: set[str] = set()

    def run(name: str, fn) -> None:
        try:
            fn()
            status[name] = "ok"
        except ImportError:
            status[name] = "module not available"
        except Exception as exc:  # noqa: BLE001 - a broken source must not break the story
            status[name] = f"failed: {type(exc).__name__}"

    def manuscript() -> None:
        from agora.modules.publishing import api as pub

        facts = pub.manuscript_facts(db, manuscript_id) if manuscript_id else {}
        if not facts or facts["group_id"] != group_id:
            raise ImportError
        nonlocal subject_id
        subject_id = subject_id or facts["ledger_subject_id"]
        for v in facts["versions"]:
            hashes.add(v["sha256"])
            items.append(_item(f"ver:{v['id']}", v["at"], "manuscript_version",
                               f"Manuscript version {v['number']} saved (sha256 {v['sha256'][:12]}). {v['note']}".strip(), "publishing"))
            if v["seal_at"]:
                items.append(_item(f"seal:{v['seal_id']}", v["seal_at"], "seal",
                                   f"Version {v['number']} sealed (timestamped fingerprint {v['sha256'][:12]})", "seal"))
        for r in facts["reviews"]:
            items.append(_item(f"rev:{r['id']}", r["at"], "review",
                               f"An open peer review was submitted (round {r['round']}, recommendation {r['recommendation']})",
                               "publishing"))
        if facts.get("doi"):
            items.append(_item(f"doi:{manuscript_id}", facts["versions"][-1]["at"] if facts["versions"] else "", "preprint",
                               f"Preprint posted with DOI {facts['doi']}", "publishing"))

    def ledger() -> None:
        from agora.modules.ledger import api as ledger_api

        sid = subject_id or manuscript_id
        if not sid:
            raise ImportError
        for e in ledger_api.contributions_for(db, "paper", sid):
            if e["group_id"] != group_id or e["status"] in ("superseded", "disputed"):
                continue
            hashes.update(h.lower() for h in e.get("hashes") or [])
            items.append(_item(f"led:{e['id']}", e["date"], "contribution",
                               f"{e['kind']}: {e['description']}", "ledger", e["user_id"], _name(db, e["user_id"], names)))

    def ip() -> None:
        from agora.modules.ipregistry import api as ip_api

        seen: set[str] = set()
        for h in sorted(hashes):
            for rec in ip_api.records_for_hash(db, h, requester_id):
                if rec["id"] in seen or (rec.get("group_id") not in (None, group_id)):
                    continue
                seen.add(rec["id"])
                at = (rec.get("timestamp") or {}).get("at") or rec["created_at"]
                items.append(_item(f"ip:{rec['id']}", at, "ip_record",
                                   f"IP registry record ({rec['kind']}): {rec['title']}", "ipregistry", rec["owner_id"],
                                   _name(db, rec["owner_id"], names)))

    def milestones() -> None:
        rows = db.execute(select(EventLog).where(EventLog.type.in_(MILESTONE_EVENTS)).order_by(EventLog.created_at)).scalars()
        rows2 = db.execute(select(EventLog).where(EventLog.type.like("paperroom.%"))).scalars()
        for e in [*rows, *rows2]:
            if (e.payload or {}).get("group_id") != group_id:
                continue
            if e.type == "publishing.review_submitted":
                continue  # already covered with its own timestamp by the manuscript source
            items.append(_item(f"evt:{e.id}", e.created_at, "milestone", f"Group milestone: {e.type}", "events"))

    def optins() -> None:
        rows = list(db.execute(select(MakingofOptIn).where(MakingofOptIn.group_id == group_id)).scalars())
        for o in rows:
            who = _name(db, o.owner_id, names)
            if o.item_kind == "vault":
                from agora.modules.vault import api as vault_api

                at = _seal_at(db, vault_api.entry_seal_id(db, o.item_id))
                if at:
                    items.append(_item(f"vault:{o.item_id}", at, "vault_entry",
                                       "A private vault entry was sealed (timestamp only, content not shown)", "vault",
                                       o.owner_id, who, private=True))
            elif o.item_kind == "deadend":
                from agora.modules.feed import api as feed_api

                for d in feed_api.export_user_data(db, o.owner_id)["dead_ends"]:
                    if d["id"] == o.item_id:
                        items.append(_item(f"dead:{d['id']}", d["created_at"], "dead_end",
                                           f"Dead end shared by its author: {d['title']}", "feed", o.owner_id, who, private=True))

    run("manuscript", manuscript)
    run("ledger", ledger)
    run("ipregistry", ip)
    run("events", milestones)
    run("optins", optins)
    items = [i for i in items if i["at"]]
    items.sort(key=lambda i: (i["at"], i["id"]))
    for n, i in enumerate(items, 1):
        i["ref"] = f"T{n}"
    return items, status
