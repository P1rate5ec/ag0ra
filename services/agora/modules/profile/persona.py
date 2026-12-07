"""Verified pseudonyms: a pen name plus badges derived from the real profile, never the identity itself."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Conflict, NotFound
from agora.core.models import User

from .models import Persona, Profile
from .schemas import PersonaIn
from .service import get_row

STAGE_LABEL = {"phd_student": "PhD student", "postdoc": "Postdoc", "faculty": "Faculty"}


def candidate_badges(db: Session, user_id: str, persona: Persona) -> dict[str, str]:
    """Badges the person could show, with text computed from the current profile.

    orcid: the user signed in through ORCID (Keycloak), so the ID is proven.
    career: needs a moderator to confirm evidence (career_verified); the text names stage and first field only.
    industry: also needs the career confirmation.
    """
    out: dict[str, str] = {}
    user = db.get(User, user_id)
    if user is not None and user.orcid:
        out["orcid"] = "ORCID-verified"
    row: Profile | None = get_row(db, user_id)
    if row is not None and persona.career_verified:
        field = (row.fields[0].lower() if row.fields else "")
        if row.career_stage in STAGE_LABEL:
            label = STAGE_LABEL[row.career_stage]
            out["career"] = f"{label}, {field}" if field else label
        if row.career_stage == "industry":
            out["industry"] = "Works in industry"
    return out


def shown_badges(db: Session, persona: Persona) -> list[str]:
    cands = candidate_badges(db, persona.user_id, persona)
    return [cands[k] for k in persona.show_badges if k in cands]


def persona_for(db: Session, user_id: str) -> dict[str, Any] | None:
    p = db.execute(select(Persona).where(Persona.user_id == user_id, Persona.enabled.is_(True))).scalar_one_or_none()
    if p is None:
        return None
    return {"persona_id": p.id, "pen_name": p.pen_name, "badges": shown_badges(db, p), "is_pseudonym": True}


def set_persona(db: Session, user_id: str, body: PersonaIn) -> Persona:
    taken = db.execute(select(Persona).where(Persona.pen_name.ilike(body.pen_name))).scalar_one_or_none()
    if taken is not None and taken.user_id != user_id:
        raise Conflict("that pen name is taken")
    real = db.get(User, user_id)
    if real is not None and body.pen_name.strip().lower() == (real.display_name or "").strip().lower():
        raise BadRequest("pick a pen name that is not your real name")
    p = db.execute(select(Persona).where(Persona.user_id == user_id)).scalar_one_or_none()
    if p is None:
        p = Persona(user_id=user_id, pen_name=body.pen_name)
        db.add(p)
    p.pen_name, p.enabled, p.show_badges = body.pen_name, body.enabled, list(body.show_badges)
    db.flush()
    return p


def mine(db: Session, user_id: str) -> dict[str, Any]:
    p = db.execute(select(Persona).where(Persona.user_id == user_id)).scalar_one_or_none()
    if p is None:
        raise NotFound("no pen name yet")
    cands = candidate_badges(db, user_id, p)
    return {"pen_name": p.pen_name, "enabled": p.enabled, "show_badges": p.show_badges,
            "available_badges": cands, "career_verified": p.career_verified,
            "preview_badges": shown_badges(db, p)}


def verify_career(db: Session, user_id: str, verified: bool) -> None:
    p = db.execute(select(Persona).where(Persona.user_id == user_id)).scalar_one_or_none()
    if p is None:
        raise NotFound("no pen name for that user")
    p.career_verified = verified
    db.flush()
