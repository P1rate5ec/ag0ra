"""CRediT (Contributor Roles Taxonomy) export: author list + contribution statement."""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest
from agora.core.models import User

from . import agreements, contributions
from .models import LedgerCreditMapping

CREDIT_ROLES = [
    "Conceptualization", "Data curation", "Formal analysis", "Funding acquisition", "Investigation", "Methodology",
    "Project administration", "Resources", "Software", "Supervision", "Validation", "Visualization",
    "Writing - original draft", "Writing - review & editing",
]

DEFAULT_MAPPING: dict[str, list[str]] = {
    "idea": ["Conceptualization", "Methodology"],
    "data": ["Data curation", "Investigation"],
    "code": ["Software"],
    "writing": ["Writing - original draft"],
    "analysis": ["Formal analysis"],
    "review": ["Writing - review & editing", "Validation"],
    "funding": ["Funding acquisition", "Resources"],
    "supervision": ["Supervision", "Project administration"],
    "other": [],
}


def mapping_for(db: Session, group_id: str) -> dict[str, list[str]]:
    m = {k: list(v) for k, v in DEFAULT_MAPPING.items()}
    for row in db.execute(select(LedgerCreditMapping).where(LedgerCreditMapping.group_id == group_id)).scalars():
        m[row.kind] = list(row.roles)
    return m


def set_mapping(db: Session, group_id: str, kind: str, roles: list[str]) -> dict[str, list[str]]:
    if kind not in contributions.KINDS:
        raise BadRequest("unknown kind")
    bad = [r for r in roles if r not in CREDIT_ROLES]
    if bad:
        raise BadRequest(f"unknown CRediT role: {bad[0]}")
    row = db.execute(select(LedgerCreditMapping).where(
        LedgerCreditMapping.group_id == group_id, LedgerCreditMapping.kind == kind)).scalar_one_or_none()
    if row is None:
        db.add(LedgerCreditMapping(group_id=group_id, kind=kind, roles=roles))
    else:
        row.roles = roles
    db.flush()
    return mapping_for(db, group_id)


def credit_statement(db: Session, group_id: str, subject_id: str) -> dict[str, Any]:
    """{"authors": [{user_id, name, roles, contributions}], "statement": str, "roles": {role: [names]}}.

    Disputed and superseded entries are left out. Authors follow the active agreement's authorship order
    when set; anyone not listed there follows, most contributions first.
    """
    mapping = mapping_for(db, group_id)
    per_user_roles: dict[str, set[str]] = defaultdict(set)
    counts: Counter[str] = Counter()
    for e in contributions.entries(db, group_id, subject_id):
        if e["status"] in ("superseded", "disputed"):
            continue
        counts[e["user_id"]] += 1
        per_user_roles[e["user_id"]].update(e["credit_roles"] or mapping.get(e["kind"], []))
    order = [u for u in agreements.authorship_order(db, group_id) if u in counts]
    order += [u for u, _ in counts.most_common() if u not in order]
    names = {u.id: (u.display_name or "Unnamed contributor") for u in
             db.execute(select(User).where(User.id.in_(order))).scalars()} if order else {}
    authors = [{"user_id": u, "name": names.get(u, u), "roles": [r for r in CREDIT_ROLES if r in per_user_roles[u]],
                "contributions": counts[u]} for u in order]
    roles: dict[str, list[str]] = {r: [a["name"] for a in authors if r in a["roles"]] for r in CREDIT_ROLES}
    roles = {r: n for r, n in roles.items() if n}
    statement = " ".join(f"{a['name']}: {', '.join(a['roles'])}." for a in authors if a["roles"])
    return {"subject_id": subject_id, "authors": authors, "statement": statement, "roles": roles,
            "taxonomy": "CRediT (https://credit.niso.org)", "note": "Generated from the contribution ledger; disputed entries excluded. Authors should review before submission."}
