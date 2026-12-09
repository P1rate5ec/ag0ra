from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.auth import Principal, get_principal, require_human, require_member_human, require_moderator
from agora.core.db import get_db
from agora.core.errors import Forbidden, NotFound
from agora.modules.tripwire.api import exports_open

from . import awards, rules, service

router = APIRouter(prefix="/reputation", tags=["reputation"])


def _human(p: Principal) -> None:
    if p.is_agent:
        raise Forbidden("AI agents do not hold rank or Radiants")


class SettingsIn(BaseModel):
    rank_visibility: Literal["public", "connections", "private"]


class AwardIn(BaseModel):
    kind: Literal["peer", "prime_radiant", "vault", "seldon_crisis", "whisper_ship"]
    receiver_id: str = Field(max_length=64)
    group_id: str | None = Field(default=None, max_length=64)
    target_kind: str | None = Field(default=None, max_length=32)
    target_id: str | None = Field(default=None, max_length=200)
    note: str = Field(default="", max_length=500)


class VisibleIn(BaseModel):
    visible: bool


class ReasonIn(BaseModel):
    reason: str = Field(default="", max_length=300)


class FlagIn(BaseModel):
    value: bool


class RecognitionIn(BaseModel):
    enabled: bool


@router.get("/ladder")
def ladder(p: Principal = Depends(get_principal)) -> dict:
    return rules.ladder()


@router.get("/me")
def me(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    _human(p)
    return {"user_id": p.user_id, "rank": service.rank(db, p.user_id),
            "recent": service.recent_credits(db, p.user_id),
            "awards": [awards.award_view(a) for a in awards.awards_for(db, p.user_id)],
            "chronons": service.chronons(db, p.user_id), "vectors": service.vectors(db, p.user_id),
            "unlocks": service.unlocks(db, p.user_id), "peer_awards_left": awards.peer_awards_left(db, p.user_id),
            "settings": service.settings_view(db, p.user_id), "proposal": True}


@router.get("/me/export", dependencies=[Depends(exports_open)])
def export_me(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return service.export_user_data(db, p.user_id)


@router.get("/settings")
def get_settings(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    _human(p)
    return service.settings_view(db, p.user_id)


@router.put("/settings")
def put_settings(body: SettingsIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return service.set_visibility(db, p.user_id, body.rank_visibility)


@router.get("/user/{user_id}")
def user_rank(user_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    out = awards.public_view(db, user_id, p.user_id)
    if out is None:
        raise NotFound("member not found")
    return out


@router.post("/awards")
def give_award(body: AwardIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return awards.give(db, p.user_id, body.kind, body.receiver_id, giver_is_moderator=p.is_moderator,
                       group_id=body.group_id, target_kind=body.target_kind, target_id=body.target_id, note=body.note)


@router.post("/awards/{award_id}/visibility")
def award_visibility(award_id: str, body: VisibleIn, p: Principal = Depends(require_human),
                     db: Session = Depends(get_db)) -> dict:
    return awards.set_visible(db, award_id, p.user_id, body.visible)


@router.post("/awards/{award_id}/revoke")
def revoke_award(award_id: str, body: ReasonIn, p: Principal = Depends(require_moderator),
                 db: Session = Depends(get_db)) -> dict:
    return awards.revoke(db, award_id, body.reason)


@router.post("/groups/{group_id}/recognition")
def group_recognition(group_id: str, body: RecognitionIn, p: Principal = Depends(require_human),
                      db: Session = Depends(get_db)) -> dict:
    groups.require_group_admin(db, group_id, p.user_id)
    return service.set_recognition(db, group_id, body.enabled)


@router.get("/groups/{group_id}/recognition")
def get_group_recognition(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    groups.require_member(db, group_id, p.user_id)
    return {"group_id": group_id, "recognition_enabled": service.recognition_enabled(db, group_id)}


# ---- staff ------------------------------------------------------------------------------------------------

@router.get("/admin/users/{user_id}/credits")
def admin_credits(user_id: str, p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> list[dict]:
    return service.recent_credits(db, user_id, limit=200)


@router.post("/admin/credits/{credit_id}/reverse")
def admin_reverse(credit_id: str, body: ReasonIn, p: Principal = Depends(require_moderator),
                  db: Session = Depends(get_db)) -> dict:
    row = service.reverse(db, credit_id, body.reason or "reversed by a moderator")
    if row is None:
        raise NotFound("no live credit with that id")
    return service.credit_view(row)


@router.post("/admin/users/{user_id}/review")
def admin_review(user_id: str, body: FlagIn, p: Principal = Depends(require_moderator),
                 db: Session = Depends(get_db)) -> dict:
    row = service.settings_row(db, user_id, create=True)
    assert row is not None
    row.under_review = body.value
    db.flush()
    return service.settings_view(db, user_id)


@router.post("/admin/users/{user_id}/bombadil-nod")
def admin_nod(user_id: str, body: FlagIn, p: Principal = Depends(require_moderator),
              db: Session = Depends(get_db)) -> dict:
    row = service.settings_row(db, user_id, create=True)
    assert row is not None
    row.bombadil_nod = body.value
    db.flush()
    return service.rank(db, user_id)
