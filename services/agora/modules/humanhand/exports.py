"""Exports: a journal AI-use disclosure draft and an inventorship-evidence bundle for a patent attorney."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.ids import utcnow

from . import service as S
from .models import HHRecord

JOURNAL_NOTE = ("Draft for the authors to edit. It follows common journal practice (e.g. ICMJE recommendations): AI "
                "tools are not listed as authors, their use is described in general terms in the methods or "
                "acknowledgements, and the human authors take responsibility for the content. Items marked "
                "(unverified) were not confirmed by the person named or were not sealed. Check your journal's policy.")
PATENT_NOTE = ("Evidence only. Inventorship is a legal determination made under the applicable law (for example "
               "Canadian or US patent law) by a patent agent, attorney, patent office or court, not by Agora. AI "
               "systems cannot be named as inventors in most jurisdictions. This bundle does not say whether "
               "anything is patentable or who the inventors are.")


def _names(items: list[str]) -> str:
    items = list(dict.fromkeys(items))
    if len(items) <= 1:
        return items[0] if items else ""
    return ", ".join(items[:-1]) + " and " + items[-1]


def journal_statement(db: Session, r: HHRecord) -> dict[str, Any]:
    d = S.record_dict(db, r)
    sealed = r.status == "sealed"
    tools = [a["agent_or_model"] for a in d["ai_involvement"]]
    tasks = sorted({t for a in d["ai_involvement"] for t in a["tasks"]})
    parts = []
    if tools:
        parts.append(f"AI tools ({_names(tools)}) were used to assist with: {', '.join(tasks) or 'unspecified tasks'}.")
    else:
        parts.append("No AI tool use was declared in this record.")
    by_cat: dict[str, list[str]] = {}
    for e in d["human_contributions"]:
        mark = "" if (e["confirmed"] and sealed) else " (unverified)"
        by_cat.setdefault(e["category_label"].lower(), []).append(e["name"] + mark)
    for cat, people in by_cat.items():
        parts.append(f"{cat.capitalize()}: {_names(people)}.")
    parts.append("The human authors reviewed and edited all AI-assisted output and take full responsibility for the "
                 "content of this work.")
    return {"format": "agora-ai-use-disclosure/v1", "record_id": r.id, "sealed": sealed, "seal_id": r.seal_id,
            "statement_text": " ".join(parts), "note": JOURNAL_NOTE, "statement": S.STATEMENT}


def inventorship_bundle(db: Session, r: HHRecord) -> dict[str, Any]:
    d = S.record_dict(db, r)
    people: dict[str, dict] = {}
    for e in d["human_contributions"]:
        p = people.setdefault(e["user_id"], {"user_id": e["user_id"], "name": e["name"], "contributions": []})
        p["contributions"].append(e)
    proofs: dict[str, Any] = {}
    trail: list[dict] = []
    try:
        from agora.modules.seal import api as seal_api

        seal_ids = [r.seal_id] if r.seal_id else []
        seal_ids += [ev["ref"] for e in d["human_contributions"] for ev in e["evidence"] if ev["type"] == "seal"]
        for sid in dict.fromkeys(seal_ids):
            b = seal_api.proof_bundle(db, sid)
            if b:
                proofs[sid] = b
    except ImportError:
        proofs = {}
    try:
        from agora.modules.ipregistry import api as ip

        trail = ip.trail_for(db, r.item_id)
    except ImportError:
        trail = []
    return {"format": "agora-inventorship-evidence/v1", "exported_at": utcnow().isoformat(), "note": PATENT_NOTE,
            "statement": S.STATEMENT, "record": d,
            "conception_entries": [e for e in d["human_contributions"] if e["category"] == "conception"],
            "by_person": list(people.values()), "ai_involvement": d["ai_involvement"], "item_trail": trail,
            "proofs": proofs, "unverified": [e["id"] for e in d["human_contributions"] if not e["confirmed"]]
            + ([] if r.status == "sealed" else ["record not sealed"]),
            "how_to_verify": "Hash the record body (see record_sha256) and verify the seal proof bundle offline with "
                             "Agora's seal verify.py; evidence references point to ledger entries and seals."}
