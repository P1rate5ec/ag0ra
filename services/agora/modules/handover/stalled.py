"""Stalled projects: listed privately, matched to people, redacted teaser, credit agreed before disclosure."""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups as core_groups
from agora.core.errors import BadRequest, Conflict, NotFound
from agora.core.notify import notify

from .models import HandoverMatch, HandoverProject

log = logging.getLogger("agora.handover")
MAX_MATCHES = 5


def create(db: Session, group_id: str, user_id: str, title: str, summary: str, skills: list[str],
           credit_offered: str) -> dict:
    core_groups.require_member(db, group_id, user_id)
    if not credit_offered.strip():
        raise BadRequest("say what credit you offer (for example authorship, acknowledgement)")
    p = HandoverProject(group_id=group_id, created_by=user_id, title=title.strip(), summary=summary.strip(),
                        skills=[s.strip()[:80] for s in skills if s.strip()][:15], credit_offered=credit_offered.strip())
    db.add(p)
    db.flush()
    return project_out(db, p)


def _project_for_member(db: Session, project_id: str, user_id: str) -> HandoverProject:
    p = db.get(HandoverProject, project_id)
    if p is None or not core_groups.is_member(db, p.group_id, user_id):
        raise NotFound("project not found")
    return p


def project_out(db: Session, p: HandoverProject) -> dict:
    matches = db.execute(select(HandoverMatch).where(HandoverMatch.project_id == p.id)).scalars().all()
    # The matched person's identity is shown to the group only once they said they are interested.
    visible = [{"id": m.id, "user_id": m.user_id, "status": m.status, "terms": m.terms}
               for m in matches if m.status in ("interested", "terms_proposed", "agreed")]
    return {"id": p.id, "group_id": p.group_id, "title": p.title, "summary": p.summary, "skills": p.skills,
            "credit_offered": p.credit_offered, "status": p.status, "offered_count": len(matches), "matches": visible}


def list_for_group(db: Session, group_id: str, user_id: str) -> list[dict]:
    core_groups.require_member(db, group_id, user_id)
    rows = db.execute(select(HandoverProject).where(HandoverProject.group_id == group_id)).scalars()
    return [project_out(db, p) for p in rows]


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as moderation
    except ImportError:
        return False
    return moderation.is_blocked(db, a, b)


def find_matches(db: Session, project_id: str, user_id: str) -> dict:
    p = _project_for_member(db, project_id, user_id)
    if p.status != "open":
        raise Conflict("project closed")
    members = core_groups.member_ids(db, p.group_id)
    already = set(db.execute(select(HandoverMatch.user_id).where(HandoverMatch.project_id == p.id)).scalars())
    try:
        from agora.modules.matching import api as matching

        hits = matching.search_people(db, " ".join([*p.skills, p.summary]), exclude_user_ids=[*members, *already],
                                      limit=MAX_MATCHES * 2)
    except Exception:  # noqa: BLE001 - matching unavailable: no new matches
        log.info("matching unavailable for handover project")
        hits = []
    added = 0
    for h in hits:
        uid = h["user_id"]
        if added >= MAX_MATCHES or uid in already or uid in members or _blocked(db, uid, p.created_by):
            continue
        db.add(HandoverMatch(project_id=p.id, user_id=uid, status="offered"))
        notify(db, uid, "handover.offer", "A group has unfinished work that fits your skills",
               "Open it to see a short anonymous teaser.", {"project_id": p.id})
        added += 1
    db.flush()
    return {**project_out(db, p), "new_offers": added}


def _match_for_person(db: Session, match_id: str, user_id: str) -> tuple[HandoverMatch, HandoverProject]:
    m = db.get(HandoverMatch, match_id)
    if m is None or m.user_id != user_id:
        raise NotFound("offer not found")
    p = db.get(HandoverProject, m.project_id)
    if p is None:
        raise NotFound("offer not found")
    return m, p


def offer_out(m: HandoverMatch, p: HandoverProject) -> dict:
    out = {"id": m.id, "status": m.status, "skills": p.skills, "credit_offered": p.credit_offered,
           "terms": m.terms, "teaser": "A group has a stalled project that needs: " + (", ".join(p.skills) or "your skills")}
    if m.status == "agreed":  # details only after credit terms are agreed and recorded
        out.update(title=p.title, summary=p.summary, group_id=p.group_id, project_id=p.id)
    return out


def my_offers(db: Session, user_id: str) -> list[dict]:
    rows = db.execute(select(HandoverMatch).where(HandoverMatch.user_id == user_id)).scalars().all()
    out = []
    for m in rows:
        p = db.get(HandoverProject, m.project_id)
        if p is not None:
            out.append(offer_out(m, p))
    return out


def express_interest(db: Session, match_id: str, user_id: str, interested: bool) -> dict:
    m, p = _match_for_person(db, match_id, user_id)
    if m.status != "offered":
        raise Conflict("already answered")
    m.status = "interested" if interested else "declined"
    db.flush()
    if interested:
        for uid in core_groups.member_ids(db, p.group_id, humans_only=True):
            notify(db, uid, "handover.interest", "Someone is interested in your stalled project",
                   "Propose credit terms to continue.", {"project_id": p.id})
    return offer_out(m, p)


def propose_terms(db: Session, project_id: str, match_id: str, user_id: str, terms: str) -> dict:
    p = _project_for_member(db, project_id, user_id)
    m = db.get(HandoverMatch, match_id)
    if m is None or m.project_id != p.id:
        raise NotFound("match not found")
    if m.status not in ("interested", "terms_proposed"):
        raise Conflict("the person has not said they are interested")
    m.terms = terms.strip()
    m.proposed_by = user_id
    m.status = "terms_proposed"
    db.flush()
    notify(db, m.user_id, "handover.terms", "Credit terms proposed", "Review the credit terms.", {"match_id": m.id})
    return project_out(db, p)


def accept_terms(db: Session, match_id: str, user_id: str, accept: bool) -> dict:
    m, p = _match_for_person(db, match_id, user_id)
    if m.status != "terms_proposed" or not m.terms:
        raise Conflict("no terms to accept")
    if not accept:
        m.status = "interested"
        m.terms = None
        db.flush()
        return offer_out(m, p)
    entry_id = None
    try:
        from agora.modules.ledger import api as ledger

        # The ledger records entries by group members, so the proposing member records the agreement on the
        # project, naming the person who will finish it.
        recorder = m.proposed_by if m.proposed_by and core_groups.is_member(db, p.group_id, m.proposed_by) else p.created_by
        entry = ledger.log_contribution(db, p.group_id, p.id, recorder, "other",
                                        f"Credit agreement (handover) with user {m.user_id}: {m.terms}"[:2000])
        entry_id = entry.get("id")
    except Exception:  # details stay hidden unless the agreement is recorded
        log.exception("could not record handover agreement in the ledger")
        raise Conflict("could not record the credit agreement; try again later") from None
    m.ledger_entry_id = entry_id
    m.status = "agreed"
    db.flush()
    for uid in core_groups.member_ids(db, p.group_id, humans_only=True):
        notify(db, uid, "handover.agreed", "Credit terms agreed", "Project details are now shared.", {"project_id": p.id})
    return offer_out(m, p)
