"""Two-Way References logic. Anonymity rules (see README threat model):

- Counterparties see only a per-thread random participant id, a pen name and badges. Never a user id,
  persona id, evidence type, email, or the number of people asked / who declined.
- Anything a caller may not see answers 404 "not found", whether it exists or not.
- An inquiry needs at least MIN_POOL eligible responders, so a lab with one or two alumni cannot be asked.
"""
from __future__ import annotations

import os
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, NotFound
from agora.core.ids import utcnow
from agora.core.models import User

from .models import Affiliation, Lab

MIN_POOL = 3
INQUIRY_DAYS = 30
THREAD_DAYS = 14
EVIDENCE = ("coauthorship", "email_domain", "orcid_employment")
SCALE_QUESTIONS = ("mentoring", "hours", "authorship_fairness", "funding_stability")
JOIN_AGAIN = ("yes", "no", "unsure")
QUESTIONS = {
    "mentoring": "How good was the mentoring? (1 poor - 5 excellent)",
    "hours": "Were the expected hours sustainable? (1 no - 5 yes)",
    "authorship_fairness": "Was authorship decided fairly? (1 no - 5 yes)",
    "funding_stability": "Was funding stable? (1 no - 5 yes)",
    "would_join_again": "Would you join again? (yes / no / unsure)",
}
DISCLAIMER = ("Private conversation under pen names. One person's experience, not a rating of the lab. "
              "Do not share names or details that identify anyone.")
NOT_FOUND = "not found"


def flag_enabled() -> bool:
    return os.environ.get("AGORA_FLAG_LABREFS", "0") == "1"


# ---------------------------------------------------------------- helpers
def _norm_orcid(s: str | None) -> str:
    return (s or "").strip().lower().replace("https://orcid.org/", "").replace("http://orcid.org/", "")


def _domain(email: str | None) -> str:
    return (email or "").rsplit("@", 1)[-1].strip().lower() if email and "@" in email else ""


def _domain_matches(domain: str, lab_domain: str) -> bool:
    lab_domain = (lab_domain or "").strip().lower()
    return bool(domain and lab_domain) and (domain == lab_domain or domain.endswith("." + lab_domain))


def _persona(db: Session, user_id: str) -> dict[str, Any] | None:
    try:
        from agora.modules.profile import api as profile_api

        p = profile_api.persona_for(db, user_id)
    except Exception:  # noqa: BLE001
        return None
    if not p:
        return None
    return {"pen_name": p.get("pen_name", ""), "badges": list(p.get("badges") or [])}  # never persona_id


def _require_persona(db: Session, user_id: str) -> dict[str, Any]:
    p = _persona(db, user_id)
    if p is None:
        raise BadRequest("set and enable a pen name in your profile first")
    return p


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as mod_api

        return mod_api.is_blocked(db, a, b)
    except Exception:  # noqa: BLE001
        return False


def _rate_ok(db: Session, user_id: str, action: str, limit: int, per: int) -> bool:
    try:
        from agora.modules.moderation import api as mod_api

        return mod_api.allow_action(db, user_id, f"labrefs.{action}", limit, per)
    except Exception:  # noqa: BLE001
        return True


def _check_text(text: str) -> None:
    try:
        from agora.modules.moderation import api as mod_api

        ok, _reasons = mod_api.check_text(text)
    except Exception:  # noqa: BLE001
        ok = True
    if not ok:
        raise BadRequest("message was not accepted by the content filter; please rephrase")


def _aware(dt):
    return dt if dt.tzinfo else dt.replace(tzinfo=utcnow().tzinfo)


class OrcidEmploymentClient:
    """Reads employment records from ORCID. The default fake returns nothing (no network)."""

    def employers(self, orcid: str) -> list[str]:  # domains or organisation names
        return []


_orcid_client: OrcidEmploymentClient = OrcidEmploymentClient()


def set_orcid_client(c: OrcidEmploymentClient) -> None:
    global _orcid_client
    _orcid_client = c


# ---------------------------------------------------------------- labs and affiliations
def lab_view(lab: Lab) -> dict[str, Any]:
    return {"id": lab.id, "name": lab.name, "institution_domain": lab.institution_domain}


def create_lab(db: Session, user_id: str, name: str, pi_orcid: str, institution_domain: str) -> Lab:
    if not name.strip() or not _norm_orcid(pi_orcid):
        raise BadRequest("name and the PI's ORCID are required")
    lab = Lab(name=name.strip(), pi_orcid=_norm_orcid(pi_orcid), institution_domain=institution_domain.strip().lower(),
              created_by=user_id)
    db.add(lab)
    db.flush()
    return lab


def list_labs(db: Session, q: str = "") -> list[Lab]:
    stmt = select(Lab).order_by(Lab.name).limit(50)
    if q:
        stmt = stmt.where(Lab.name.ilike(f"%{q}%"))
    return list(db.execute(stmt).scalars())


def get_lab(db: Session, lab_id: str) -> Lab:
    lab = db.get(Lab, lab_id)
    if lab is None:
        raise NotFound(NOT_FOUND)
    return lab


def _pi_user_ids(db: Session, lab: Lab) -> set[str]:
    rows = db.execute(select(User.id, User.orcid).where(User.orcid.is_not(None))).all()
    return {uid for uid, orc in rows if _norm_orcid(orc) == lab.pi_orcid}


def _verify(db: Session, user: User, lab: Lab, evidence: str) -> bool:
    if evidence == "email_domain":
        return _domain_matches(_domain(user.email), lab.institution_domain)
    if evidence == "orcid_employment":
        if not user.orcid:
            return False
        found = [e.strip().lower() for e in _orcid_client.employers(_norm_orcid(user.orcid))]
        return any(_domain_matches(e, lab.institution_domain) or e == lab.name.lower() for e in found)
    if evidence == "coauthorship":
        try:
            from agora.modules.integrations import api as integ
        except Exception:  # noqa: BLE001
            return False
        keys = {_norm_orcid(k) for k in integ.coauthor_keys(db, user.id)}
        if lab.pi_orcid in keys:
            return True
        mine = {w.get("doi") for w in integ.works_for(db, user.id) if w.get("doi")}
        for pi_id in _pi_user_ids(db, lab):
            if mine & {w.get("doi") for w in integ.works_for(db, pi_id) if w.get("doi")}:
                return True
    return False


def claim_affiliation(db: Session, user_id: str, lab_id: str, status: str, evidence: str) -> Affiliation:
    lab = get_lab(db, lab_id)
    user = db.get(User, user_id)
    if status not in ("former", "current") or evidence not in EVIDENCE:
        raise BadRequest("status must be former|current and evidence one of " + "|".join(EVIDENCE))
    is_pi = user is not None and (_norm_orcid(user.orcid) == lab.pi_orcid or user_id in _pi_user_ids(db, lab))
    if user is None or is_pi or not _verify(db, user, lab, evidence):
        raise BadRequest("could not verify this affiliation")
    aff = db.execute(select(Affiliation).where(Affiliation.lab_id == lab_id, Affiliation.user_id == user_id)).scalar_one_or_none()
    if aff is None:
        aff = Affiliation(lab_id=lab_id, user_id=user_id)
        db.add(aff)
    aff.status, aff.evidence = status, evidence
    aff.open_to_questions = status == "former"  # current members are asked only if they opt in
    db.flush()
    return aff


def my_affiliations(db: Session, user_id: str) -> list[Affiliation]:
    return list(db.execute(select(Affiliation).where(Affiliation.user_id == user_id)).scalars())


def set_open(db: Session, user_id: str, aff_id: str, open_: bool) -> Affiliation:
    aff = db.get(Affiliation, aff_id)
    if aff is None or aff.user_id != user_id:
        raise NotFound(NOT_FOUND)
    aff.open_to_questions = open_
    db.flush()
    return aff


def aff_view(a: Affiliation) -> dict[str, Any]:
    return {"id": a.id, "lab_id": a.lab_id, "status": a.status, "evidence": a.evidence, "open_to_questions": a.open_to_questions}


def eligible_members(db: Session, lab: Lab, candidate_id: str) -> list[str]:
    pis = _pi_user_ids(db, lab)
    affs = db.execute(select(Affiliation).where(Affiliation.lab_id == lab.id, Affiliation.open_to_questions.is_(True))).scalars()
    ids = [a.user_id for a in affs if a.user_id != candidate_id and a.user_id not in pis]
    if not ids:
        return []
    users = db.execute(select(User).where(User.id.in_(ids))).scalars()
    active = {u.id for u in users if u.status == "active" and not u.is_agent}
    return [i for i in ids if i in active and not _blocked(db, candidate_id, i)]


def pool_ok(db: Session, lab_id: str, candidate_id: str) -> bool:
    return len(eligible_members(db, get_lab(db, lab_id), candidate_id)) >= MIN_POOL
