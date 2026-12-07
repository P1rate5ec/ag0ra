"""Many Hands logic: freeze + seal protocol, recruit, sign terms, sealed blinded submissions, pooled release."""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import Group
from agora.core.notify import notify

from . import schema as sch
from .models import MHInvite, MHLab, MHProtocolVersion, MHStudy, MHSubmission

log = logging.getLogger("agora.manyhands")
RULES = ("alphabetical_by_lab", "submission_order", "proposer_first_then_alphabetical", "proposer_first_then_submission_order")
DISCLAIMER = ("This is a shared statement of intent between labs, not legal advice and not a legally binding contract. "
              "Institutions may need their own approvals (ethics, data sharing).")


def _canon(o: Any) -> bytes:
    return json.dumps(o, sort_keys=True, separators=(",", ":"), default=str).encode()


def sha(o: Any) -> str:
    return hashlib.sha256(_canon(o)).hexdigest()


def aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=UTC)


def terms_text(s: MHStudy) -> str:
    order = {"alphabetical_by_lab": "Authors are listed alphabetically by lab name.",
             "submission_order": "Authors are listed in the order labs submitted valid data.",
             "proposer_first_then_alphabetical": "The proposer is listed first, then labs alphabetically.",
             "proposer_first_then_submission_order": "The proposer is listed first, then labs in order of valid submission."}[s.authorship_rule]
    return (f"Many Hands collaboration terms for: {s.title}\n"
            "1. Every participating lab that returns valid data by the deadline is an author of the pooled paper.\n"
            f"2. {order}\n3. Protocol deviations must be declared with each submission.\n"
            "4. Results stay blinded from other labs until the deadline or until all labs are in; then the pooled summary is released to all participants.\n"
            f"5. Extra terms: {s.authorship_terms or 'none'}\n{DISCLAIMER}")


def get_study(db: Session, study_id: str) -> MHStudy:
    s = db.get(MHStudy, study_id)
    if s is None:
        raise NotFound("study not found")
    return s


def snapshot(s: MHStudy) -> dict:
    return {"title": s.title, "summary": s.summary, "protocol": s.protocol, "materials": s.materials,
            "required_methods": s.required_methods, "data_schema": s.data_schema, "target_labs": s.target_labs,
            "deadline": s.deadline.isoformat() if s.deadline else None, "authorship_rule": s.authorship_rule,
            "authorship_terms": s.authorship_terms, "version": s.protocol_version}


def create_study(db: Session, proposer_id: str, data: dict) -> MHStudy:
    if data.get("authorship_rule", "alphabetical_by_lab") not in RULES:
        raise BadRequest(f"authorship_rule must be one of {RULES}")
    if data.get("group_id"):
        groups.require_member(db, data["group_id"], proposer_id)
    errs = sch.check_schema(data.get("data_schema") or {})
    if errs:
        raise BadRequest("; ".join(errs))
    s = MHStudy(proposer_id=proposer_id, **data)
    db.add(s)
    db.flush()
    return s


def edit_study(db: Session, s: MHStudy, data: dict) -> MHStudy:
    if s.status != "draft":
        raise Conflict("protocol is frozen; it cannot be edited after sealing")
    if "data_schema" in data:
        errs = sch.check_schema(data["data_schema"])
        if errs:
            raise BadRequest("; ".join(errs))
    if data.get("authorship_rule", s.authorship_rule) not in RULES:
        raise BadRequest(f"authorship_rule must be one of {RULES}")
    for k, v in data.items():
        setattr(s, k, v)
    s.protocol_version += 1
    db.flush()
    return s


def freeze(db: Session, s: MHStudy) -> MHStudy:
    """Seal protocol + materials + schema + terms (version N) and open recruitment."""
    if s.status != "draft":
        raise Conflict("already frozen")
    if not s.protocol.strip() or not s.data_schema or s.deadline is None:
        raise BadRequest("protocol, data_schema and deadline are required before freezing")
    if aware(s.deadline) <= utcnow():  # type: ignore[operator]
        raise BadRequest("deadline must be in the future")
    snap = snapshot(s)
    s.protocol_hash = sha(snap)
    s.terms_hash = hashlib.sha256(terms_text(s).encode()).hexdigest()
    seal_id = None
    try:
        from agora.modules.seal import api as seal

        seal_id = seal.seal_hash(db, s.proposer_id, s.protocol_hash, "manyhands_protocol",
                                 {"study_id": s.id, "version": s.protocol_version})["seal_id"]
    except Exception:  # noqa: BLE001 - seal missing or failing must not block; the local hash is stored
        seal_id = None
    s.seal_id = seal_id
    s.status = "recruiting"
    db.add(MHProtocolVersion(study_id=s.id, version=s.protocol_version, snapshot=snap, sha256=s.protocol_hash))
    db.flush()
    events.publish(db, "manyhands.frozen", {"study_id": s.id, "version": s.protocol_version, "sha256": s.protocol_hash})
    return s


def recruit(db: Session, s: MHStudy, query: str | None, limit: int) -> list[dict]:
    if s.status != "recruiting":
        raise Conflict("study is not recruiting")
    text = query or " ".join([s.title, *s.required_methods, *map(str, s.materials)])
    try:
        from agora.modules.matching import api as matching

        found = matching.search_people(db, text, exclude_user_ids=[s.proposer_id], limit=limit)
    except Exception:  # noqa: BLE001
        found = []
    out = []
    for hit in found:
        uid = hit["user_id"]
        if _blocked(db, s.proposer_id, uid):
            continue
        if db.execute(select(MHInvite).where(MHInvite.study_id == s.id, MHInvite.user_id == uid)).scalar_one_or_none():
            continue
        inv = MHInvite(study_id=s.id, user_id=uid, score=float(hit.get("score", 0)), why=str(hit.get("why", ""))[:500])
        db.add(inv)
        notify(db, uid, "manyhands.invite", "You are invited to run a small multi-lab experiment", s.title[:200],
               {"study_id": s.id})
        out.append({"user_id": uid, "score": inv.score, "why": inv.why})
    db.flush()
    return out


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as mod

        return bool(mod.is_blocked(db, a, b))
    except Exception:  # noqa: BLE001
        return False


def labs_of(db: Session, study_id: str) -> list[MHLab]:
    return list(db.execute(select(MHLab).where(MHLab.study_id == study_id).order_by(MHLab.signed_at)).scalars())


def join(db: Session, s: MHStudy, user_id: str, group_id: str, terms_hash: str, signed_name: str) -> MHLab:
    if s.status != "recruiting":
        raise Conflict("study is not recruiting")
    if user_id == s.proposer_id:
        raise BadRequest("the proposer is already an author")
    if _blocked(db, s.proposer_id, user_id):
        raise Forbidden("you cannot join this study")
    groups.require_member(db, group_id, user_id)
    if terms_hash != s.terms_hash:
        raise BadRequest("terms_hash does not match the sealed terms; read the current terms first")
    active = [lab for lab in labs_of(db, s.id) if lab.status != "dropped"]
    if any(lab.group_id == group_id for lab in labs_of(db, s.id)):
        raise Conflict("this lab already signed")
    if len(active) >= s.target_labs:
        raise Conflict("all lab places are taken")
    g = db.get(Group, group_id)
    lab = MHLab(study_id=s.id, group_id=group_id, rep_user_id=user_id, lab_name=g.name if g else "",
                signed_terms_hash=terms_hash, signed_name=signed_name[:200])
    db.add(lab)
    inv = db.execute(select(MHInvite).where(MHInvite.study_id == s.id, MHInvite.user_id == user_id)).scalar_one_or_none()
    if inv:
        inv.status = "joined"
    db.flush()
    notify(db, s.proposer_id, "manyhands.lab_joined", "A lab signed the terms", s.title[:200], {"study_id": s.id})
    events.publish(db, "manyhands.lab_joined", {"study_id": s.id, "lab_id": lab.id, "group_id": group_id})
    return lab


def get_lab_for(db: Session, s: MHStudy, user_id: str) -> MHLab | None:
    for lab in labs_of(db, s.id):
        if lab.rep_user_id == user_id or groups.is_member(db, lab.group_id, user_id):
            return lab
    return None


def dropout(db: Session, s: MHStudy, lab: MHLab, reason: str) -> MHLab:
    if lab.status == "submitted":
        raise Conflict("data already submitted")
    lab.status, lab.dropped_reason = "dropped", reason[:500]
    db.flush()
    notify(db, s.proposer_id, "manyhands.lab_dropped", "A lab dropped out", s.title[:200], {"study_id": s.id})
    return lab


def submit(db: Session, s: MHStudy, lab: MHLab, user_id: str, rows: Any, version: int, deviations: list[str]) -> MHSubmission:
    if lab.rep_user_id != user_id:
        raise Forbidden("only the lab's representative submits")
    if s.status not in ("recruiting", "closed"):
        raise Conflict("results are released; the study no longer accepts data")
    if lab.status == "dropped":
        raise Conflict("this lab dropped out")
    if db.execute(select(MHSubmission).where(MHSubmission.lab_id == lab.id)).scalar_one_or_none():
        raise Conflict("this lab already submitted (sealed submissions cannot be replaced)")
    if version != s.protocol_version:
        raise BadRequest(f"protocol version must be {s.protocol_version}")
    errs = sch.validate_rows(s.data_schema, rows)
    if errs:
        raise BadRequest("invalid data: " + "; ".join(errs))
    digest = sha({"rows": rows, "deviations": deviations, "version": version})
    seal_id = None
    try:
        from agora.modules.seal import api as seal

        seal_id = seal.seal_hash(db, user_id, digest, "manyhands_submission", {"study_id": s.id, "lab_id": lab.id})["seal_id"]
    except Exception:  # noqa: BLE001
        seal_id = None
    late = utcnow() > aware(s.deadline)  # type: ignore[operator]
    sub = MHSubmission(study_id=s.id, lab_id=lab.id, rows=rows, protocol_version=version, deviations=deviations,
                       sha256=digest, seal_id=seal_id, late=late)
    db.add(sub)
    lab.status = "submitted"
    db.flush()
    notify(db, s.proposer_id, "manyhands.submitted", "A lab submitted sealed data", s.title[:200], {"study_id": s.id})
    events.publish(db, "manyhands.submitted", {"study_id": s.id, "lab_id": lab.id, "late": late})
    return sub


def submissions(db: Session, study_id: str) -> list[MHSubmission]:
    return list(db.execute(select(MHSubmission).where(MHSubmission.study_id == study_id).order_by(MHSubmission.submitted_at)).scalars())


def release_ready(db: Session, s: MHStudy) -> tuple[bool, str]:
    labs = [lab for lab in labs_of(db, s.id) if lab.status != "dropped"]
    if not labs:
        return False, "no labs"
    if all(lab.status == "submitted" for lab in labs):
        return True, "all labs are in"
    if utcnow() > aware(s.deadline):  # type: ignore[operator]
        return True, "deadline passed"
    return False, "waiting for labs or the deadline"


def release(db: Session, s: MHStudy, force_check: bool = True) -> MHStudy:
    if s.status == "released":
        return s
    ok, why = release_ready(db, s)
    if force_check and not ok:
        raise Conflict(f"cannot release yet: {why}")
    subs = submissions(db, s.id)
    if not subs:
        raise Conflict("no valid submissions to pool")
    lab_by_id = {lab.id: lab for lab in labs_of(db, s.id)}
    per_lab = {lab_by_id[x.lab_id].lab_name or lab_by_id[x.lab_id].id: x.rows for x in subs}
    pooled = sch.pool(s.data_schema, per_lab)
    pooled["deviations"] = {(lab_by_id[x.lab_id].lab_name or x.lab_id): x.deviations for x in subs if x.deviations}
    pooled["late_labs"] = [lab_by_id[x.lab_id].lab_name or x.lab_id for x in subs if x.late]
    authors = author_list(db, s, subs, lab_by_id)
    pooled["authors"] = authors
    pooled["submission_hashes"] = [x.sha256 for x in subs]
    s.pooled, s.status, s.released_at = pooled, "released", utcnow()
    db.flush()
    _log_credit(db, s, subs, lab_by_id)
    _handoff(db, s, authors)
    for lab in lab_by_id.values():
        notify(db, lab.rep_user_id, "manyhands.released", "Pooled results are released", s.title[:200], {"study_id": s.id})
    events.publish(db, "manyhands.released", {"study_id": s.id})
    return s


def author_list(db: Session, s: MHStudy, subs: list[MHSubmission], lab_by_id: dict[str, MHLab]) -> list[dict]:
    labs = [lab_by_id[x.lab_id] for x in subs]  # submission order
    if s.authorship_rule in ("alphabetical_by_lab", "proposer_first_then_alphabetical"):
        labs = sorted(labs, key=lambda lab: (lab.lab_name or "").lower())
    out = [{"user_id": lab.rep_user_id, "lab": lab.lab_name, "group_id": lab.group_id, "role": "lab"} for lab in labs]
    if s.authorship_rule.startswith("proposer_first"):
        out.insert(0, {"user_id": s.proposer_id, "lab": "", "group_id": s.group_id, "role": "proposer"})
    else:
        out.append({"user_id": s.proposer_id, "lab": "", "group_id": s.group_id, "role": "proposer"})
    return out


def _log_credit(db: Session, s: MHStudy, subs: list[MHSubmission], lab_by_id: dict[str, MHLab]) -> None:
    try:
        from agora.modules.ledger import api as ledger
    except Exception:  # noqa: BLE001
        return
    for x in subs:
        lab = lab_by_id[x.lab_id]
        try:
            ledger.log_contribution(db, lab.group_id, s.id, lab.rep_user_id, "data",
                                    f"Ran the Many Hands protocol '{s.title}' and returned sealed data", hashes=[x.sha256])
        except Exception:  # noqa: BLE001 - e.g. rep left the group; credit can be logged by hand
            log.warning("could not log ledger credit for lab %s", lab.id)
    if s.group_id:
        try:
            ledger.log_contribution(db, s.group_id, s.id, s.proposer_id, "idea", f"Designed and coordinated '{s.title}'",
                                    hashes=[s.protocol_hash] if s.protocol_hash else None)
        except Exception:  # noqa: BLE001
            log.warning("could not log proposer credit for study %s", s.id)


def _handoff(db: Session, s: MHStudy, authors: list[dict]) -> None:
    """Seed a draft manuscript in the proposer's group (publishing.api.create_manuscript_shell). Never blocks release."""
    s.manuscript_id = None
    if not s.group_id:
        log.info("study %s has no proposer group; no manuscript draft created", s.id)
        return
    try:
        from agora.modules.publishing import api as publishing
    except ImportError:
        log.warning("publishing module missing; no manuscript draft for study %s", s.id)
        return
    try:
        with db.begin_nested():
            res = publishing.create_manuscript_shell(db, s.proposer_id, s.title, group_id=s.group_id, authors=authors,
                                                     source_kind="manyhands", source_id=s.id, abstract=s.summary or "")
        s.manuscript_id = (res or {}).get("id")
    except Exception:  # e.g. the proposer left the group; the draft can be made by hand
        log.exception("manuscript draft for study %s failed", s.id)


def is_participant(db: Session, s: MHStudy, user_id: str) -> bool:
    return user_id == s.proposer_id or get_lab_for(db, s, user_id) is not None


def public_view(db: Session, s: MHStudy, user_id: str | None = None) -> dict:
    labs = labs_of(db, s.id)
    d = {"id": s.id, "title": s.title, "summary": s.summary, "status": s.status, "proposer_id": s.proposer_id,
         "protocol_version": s.protocol_version, "protocol_hash": s.protocol_hash, "seal_id": s.seal_id,
         "target_labs": s.target_labs, "labs_signed": len([lab for lab in labs if lab.status != "dropped"]),
         "deadline": s.deadline.isoformat() if s.deadline else None, "authorship_rule": s.authorship_rule,
         "required_methods": s.required_methods, "materials": s.materials, "data_schema": s.data_schema,
         "protocol": s.protocol, "terms": terms_text(s), "terms_hash": s.terms_hash, "manuscript_id": s.manuscript_id,
         "disclaimer": DISCLAIMER}
    return d


def export_for(db: Session, user_id: str) -> dict:
    studies = db.execute(select(MHStudy).where(MHStudy.proposer_id == user_id)).scalars().all()
    labs = db.execute(select(MHLab).where(MHLab.rep_user_id == user_id)).scalars().all()
    inv = db.execute(select(MHInvite).where(MHInvite.user_id == user_id)).scalars().all()
    subs = [db.execute(select(MHSubmission).where(MHSubmission.lab_id == lab.id)).scalar_one_or_none() for lab in labs]
    return {"studies": [{"id": s.id, "title": s.title, "status": s.status} for s in studies],
            "labs": [{"id": lab.id, "study_id": lab.study_id, "group_id": lab.group_id, "signed_at": lab.signed_at.isoformat(),
                      "signed_name": lab.signed_name, "status": lab.status} for lab in labs],
            "submissions": [{"id": x.id, "study_id": x.study_id, "sha256": x.sha256, "late": x.late, "deviations": x.deviations,
                             "rows": x.rows} for x in subs if x],
            "invites": [{"study_id": i.study_id, "status": i.status} for i in inv]}


def delete_for(db: Session, user_id: str) -> None:
    """Account deletion: remove invites and signatures' names; pseudonymise (keep sealed science, drop identity)."""
    for i in db.execute(select(MHInvite).where(MHInvite.user_id == user_id)).scalars():
        db.delete(i)
    for lab in db.execute(select(MHLab).where(MHLab.rep_user_id == user_id)).scalars():
        lab.rep_user_id, lab.signed_name = "deleted", ""
    for s in db.execute(select(MHStudy).where(MHStudy.proposer_id == user_id)).scalars():
        if s.status not in ("released",):
            s.status = "cancelled"
        s.proposer_id = "deleted"
    db.flush()
