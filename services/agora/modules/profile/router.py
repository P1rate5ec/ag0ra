from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human, require_moderator
from agora.core.db import get_db
from agora.core.errors import NotFound
from agora.modules.staffaudit import api as staffaudit

from . import onboarding, persona, service
from .schemas import ChapterIn, OnboardingIn, PersonaIn, PreviewIn, ProfileIn

router = APIRouter(prefix="/profile", tags=["profile"])


@router.get("/taxonomy")
def taxonomy(kind: str = Query("fields"), q: str = "", limit: int = Query(30, ge=1, le=100),
             _: Principal = Depends(get_principal)) -> dict[str, Any]:
    return {"kind": kind, "items": service.search_taxonomy(kind, q, limit)}


@router.get("/onboarding")
def get_onboarding(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return onboarding.state(service.get_row(db, p.user_id))


@router.put("/onboarding")
def put_onboarding(body: OnboardingIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    service.save_step(db, p.user_id, body)
    return onboarding.state(service.get_row(db, p.user_id))


@router.put("/onboarding/chapter/{chapter}")
def put_chapter(chapter: str, body: ChapterIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return onboarding.save_chapter(db, p.user_id, chapter, body.data, body.skip)


@router.post("/onboarding/finish")
def finish_onboarding(p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return onboarding.finish(db, p.user_id)


@router.post("/onboarding/later")
def finish_later(p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return onboarding.defer(db, p.user_id)


@router.post("/onboarding/preview")
def preview(body: PreviewIn | None = None, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return onboarding.preview(db, p.user_id, (body.visibility if body else None))


@router.get("/me")
def get_me(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    row = service.ensure_row(db, p.user_id)
    return service.full_view(row) | {"onboarding": onboarding.state(row)}


@router.patch("/me")
def patch_me(body: ProfileIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    row = service.apply(db, p.user_id, body)
    return service.full_view(row) | {"onboarding": onboarding.state(row)}


@router.get("/persona")
def my_persona(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return persona.mine(db, p.user_id)


@router.put("/persona")
def put_persona(body: PersonaIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    persona.set_persona(db, p.user_id, body)
    return persona.mine(db, p.user_id)


@router.post("/persona/{user_id}/verify-career")
def verify_career(user_id: str, verified: bool = True, p: Principal = Depends(require_moderator),
                  db: Session = Depends(get_db)):
    persona.verify_career(db, user_id, verified)
    staffaudit.record(db, p, "profile.verify_career", [user_id], ("persona", user_id))
    return {"ok": True}


@router.get("/{user_id}")
def get_user_profile(user_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    out = service.visible(db, user_id, p.user_id)
    if out is None:
        raise NotFound("profile not found")
    return out
