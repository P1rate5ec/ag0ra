"""Overlay journals (Phase 3): journal, editorial board, selecting reviewed preprints, decisions, journal DOI.

Ships behind AGORA_FLAG_JOURNALS (off by default): a journal without a real editorial board, COPE-style policies
and integrity checks would be a predatory journal (spec Risks). Nothing here makes Agora a recognised publisher.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import User

from . import clients, manuscripts
from . import integrity as integrity_mod
from .common import author_ids, authors_of, get_manuscript
from .models import PubBoardMember, PubDecision, PubJournal, PubReview, PubSubmission
from .review import _log_coi, conflict_reason

ROLES = ("editor_in_chief", "handling_editor", "board_member")
POLICY_KEYS = ("peer_review", "ai_use", "conflict_of_interest", "corrections", "ethics")
DEFAULT_POLICIES = {k: "TODO: write COPE-aligned policy (a human editorial board must approve it)" for k in POLICY_KEYS}


def create_journal(db: Session, admin_id: str, name: str, field: str, policies: dict[str, str] | None = None) -> PubJournal:
    j = PubJournal(name=name.strip()[:200], field=field.strip()[:100], created_by=admin_id,
                   policies={**DEFAULT_POLICIES, **(policies or {})})
    if not j.name or not j.field:
        raise BadRequest("name and field required")
    db.add(j)
    db.flush()
    return j


def get_journal(db: Session, journal_id: str) -> PubJournal:
    j = db.get(PubJournal, journal_id)
    if j is None:
        raise NotFound("journal not found")
    return j


def board(db: Session, journal_id: str) -> list[PubBoardMember]:
    return list(db.execute(select(PubBoardMember).where(PubBoardMember.journal_id == journal_id)).scalars())


def add_board_member(db: Session, journal: PubJournal, user_id: str, role: str) -> PubBoardMember:
    if role not in ROLES:
        raise BadRequest(f"role must be one of {', '.join(ROLES)}")
    u = db.get(User, user_id)
    if u is None or u.is_agent:
        raise BadRequest("board members must be human users")
    if any(m.user_id == user_id for m in board(db, journal.id)):
        raise Conflict("already on the board")
    m = PubBoardMember(journal_id=journal.id, user_id=user_id, role=role)
    db.add(m)
    db.flush()
    return m


def activation_problems(db: Session, journal: PubJournal) -> list[str]:
    probs = []
    bm = board(db, journal.id)
    if not any(m.role == "editor_in_chief" for m in bm):
        probs.append("needs an editor in chief")
    if len(bm) < 3:
        probs.append("needs at least 3 board members (real, respected researchers: human check)")
    if any(v.startswith("TODO") for v in journal.policies.values()):
        probs.append("COPE-style policies still placeholders")
    if journal.issn == "0000-0000":
        probs.append("ISSN is a placeholder")
    return probs


def activate(db: Session, journal: PubJournal, issn: str | None = None) -> PubJournal:
    if issn:
        journal.issn = issn
    probs = activation_problems(db, journal)
    if probs:
        raise Conflict("journal cannot be activated: " + "; ".join(probs))
    journal.status = "active"
    db.flush()
    return journal


def _role(db: Session, journal_id: str, user_id: str) -> PubBoardMember:
    m = next((m for m in board(db, journal_id) if m.user_id == user_id), None)
    if m is None:
        raise Forbidden("editorial board only")
    return m


def _editor_conflict(db: Session, ms_id: str, journal_id: str, editor_id: str) -> str | None:
    ms = get_manuscript(db, ms_id)
    reason = conflict_reason(db, editor_id, author_ids(db, ms.id), ms.group_id)
    if reason:
        _log_coi(db, ms.id, editor_id, "editor", reason, journal_id)
    return reason


def select_preprint(db: Session, journal: PubJournal, editor_id: str, manuscript_id: str) -> PubSubmission:
    _role(db, journal.id, editor_id)
    ms = get_manuscript(db, manuscript_id)
    if ms.status != "reviewed" or not ms.doi:
        raise Conflict("only a posted, reviewed preprint can be selected")
    if db.execute(select(PubReview.id).where(PubReview.manuscript_id == ms.id)).first() is None:
        raise Conflict("no reviews on record")
    reason = _editor_conflict(db, ms.id, journal.id, editor_id)
    if reason:
        raise Forbidden(f"you must recuse yourself: {reason}")
    if db.execute(select(PubSubmission.id).where(PubSubmission.journal_id == journal.id,
                                                 PubSubmission.manuscript_id == ms.id)).first():
        raise Conflict("already selected")
    v = manuscripts.latest_version(db, ms.id)
    assert v is not None
    scr = clients.get_screen()
    integrity = integrity_mod.screen(db, ms, v)  # local, real: overlap vs manuscripts in Agora, figures, references
    integrity["external"] = {"similarity": scr.similarity_check(v.content), "paper_mill": scr.paper_mill_screen(v.content)}
    integrity["note"] = ("local checks are advice for the editor; web-wide similarity and paper-mill screening need "
                         "an outside service (see external) and a human decision")
    sub = PubSubmission(journal_id=journal.id, manuscript_id=ms.id, version_id=v.id, selected_by=editor_id,
                        integrity=integrity)
    db.add(sub)
    db.flush()
    return sub


def decide(db: Session, journal: PubJournal, editor_id: str, submission_id: str, decision: str, reasoning: str) -> PubDecision:
    _role(db, journal.id, editor_id)
    sub = db.get(PubSubmission, submission_id)
    if sub is None or sub.journal_id != journal.id:
        raise NotFound("submission not found")
    if decision not in ("accept", "reject", "revise"):
        raise BadRequest("decision must be accept, reject or revise")
    if len(reasoning.strip()) < 20:
        raise BadRequest("recorded reasoning is required (at least a sentence)")
    if sub.status not in ("selected", "revise"):
        raise Conflict(f"submission is {sub.status}")
    reason = _editor_conflict(db, sub.manuscript_id, journal.id, editor_id)
    if reason:
        raise Forbidden(f"you must recuse yourself: {reason}")
    d = PubDecision(submission_id=sub.id, editor_id=editor_id, decision=decision, reasoning=reasoning.strip()[:5000])
    db.add(d)
    sub.status = {"accept": "accepted", "reject": "rejected", "revise": "revise"}[decision]
    if decision == "accept":
        get_manuscript(db, sub.manuscript_id).status = "accepted"
    db.flush()
    events.publish(db, "publishing.journal_decision", {"submission_id": sub.id, "journal_id": journal.id,
                                                       "decision": decision})
    return d


def consent_to_publish(db: Session, sub: PubSubmission, user_id: str) -> None:
    for a in authors_of(db, sub.manuscript_id):
        if a.user_id == user_id:
            a.journal_consent = True
            db.flush()
            return
    raise Forbidden("only a listed author can consent")


def publish_article(db: Session, journal: PubJournal, editor_id: str, submission_id: str) -> PubSubmission:
    m = _role(db, journal.id, editor_id)
    if m.role != "editor_in_chief":
        raise Forbidden("only the editor in chief publishes")
    if journal.status != "active":
        raise Conflict("journal is not active (see activation problems)")
    sub = db.get(PubSubmission, submission_id)
    if sub is None or sub.journal_id != journal.id:
        raise NotFound("submission not found")
    if sub.status != "accepted":
        raise Conflict("submission is not accepted")
    ms = get_manuscript(db, sub.manuscript_id)
    reason = _editor_conflict(db, ms.id, journal.id, editor_id)
    if reason:
        raise Forbidden(f"you must recuse yourself: {reason}")
    if not all(a.journal_consent for a in authors_of(db, ms.id)):
        raise Conflict("every author must consent to journal publication")
    res = clients.get_doi().register("article", {
        "title": ms.title, "url": f"https://agora.local/journals/{journal.id}/articles/{sub.id}",
        "date": utcnow().date().isoformat(), "journal": {"name": journal.name, "issn": journal.issn},
        "authors": [{"name": a.name} for a in authors_of(db, ms.id)], "abstract": ms.abstract})
    sub.doi, sub.crossref, sub.status = res["doi"], {k: v for k, v in res.items() if k != "doi"}, "published"
    db.flush()
    events.publish(db, "publishing.article_published", {"submission_id": sub.id, "doi": sub.doi, "journal_id": journal.id})
    return sub


def journal_view(db: Session, j: PubJournal) -> dict[str, Any]:
    return {"id": j.id, "name": j.name, "field": j.field, "issn": j.issn, "issn_is_placeholder": j.issn == "0000-0000",
            "policies": j.policies, "status": j.status, "activation_problems": activation_problems(db, j),
            "board": [{"user_id": m.user_id, "role": m.role} for m in board(db, j.id)],
            "statement": "Agora is not a recognised publisher; this journal is not indexed or accredited."}


def submission_view(db: Session, s: PubSubmission) -> dict[str, Any]:
    ds = db.execute(select(PubDecision).where(PubDecision.submission_id == s.id)).scalars()
    return {"id": s.id, "journal_id": s.journal_id, "manuscript_id": s.manuscript_id, "status": s.status,
            "integrity": s.integrity, "doi": s.doi,
            "decisions": [{"editor_id": d.editor_id, "decision": d.decision, "reasoning": d.reasoning} for d in ds]}
