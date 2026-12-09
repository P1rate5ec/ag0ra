from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups as core
from agora.core.auth import Principal, get_principal, require_human, require_member_human
from agora.core.db import get_db

from . import dm
from . import service as svc
from .models import Bot

router = APIRouter(prefix="/bots", tags=["bots"])


class BotIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    webhook_url: str = Field(max_length=500)
    description: str = Field(default="", max_length=500)
    commands: list[str] = Field(default_factory=list, max_length=10)
    is_public: bool = False


class BotPatch(BaseModel):
    webhook_url: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=500)
    is_public: bool | None = None
    status: str | None = None


class InstallIn(BaseModel):
    bot_id: str | None = None
    builtin_key: str | None = None
    config: dict = Field(default_factory=dict)


@router.get("/directory")
def directory(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return svc.directory(db)


@router.post("", status_code=201)
def register(body: BotIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    bot, secret = svc.register_bot(db, p.user_id, body.name, body.webhook_url, body.description, body.commands, body.is_public)
    return svc.public_view(bot, with_secret=secret)


@router.get("/mine")
def mine(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.execute(select(Bot).where(Bot.owner_user_id == p.user_id, Bot.status != "deleted")).scalars().all()
    return [svc.public_view(b) for b in rows]


@router.get("/dms")
def my_dms(p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return dm.my_bot_dms(db, p.user_id)


@router.post("/{bot_id}/dm")
def open_dm(bot_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    """Open (or return) a direct-message conversation between me and this bot, through Agora's bridge bot."""
    return dm.open_bot_dm(db, p.user_id, bot_id)


@router.patch("/{bot_id}")
def update(bot_id: str, body: BotPatch, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    bot = svc.owned_bot(db, bot_id, p.user_id)
    return svc.public_view(svc.update_bot(db, bot, **body.model_dump()))


@router.post("/{bot_id}/rotate-secret")
def rotate(bot_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    bot = svc.owned_bot(db, bot_id, p.user_id)
    return {"webhook_secret": svc.rotate_secret(db, bot)}


@router.delete("/{bot_id}")
def delete(bot_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    svc.delete_bot(db, svc.owned_bot(db, bot_id, p.user_id))
    return {"status": "deleted"}


@router.get("/groups/{group_id}")
def group_bots(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    core.require_member(db, group_id, p.user_id)
    return [{**svc.public_view(b), "config": i.config} for i, b in svc.group_installs(db, group_id)]


@router.post("/groups/{group_id}", status_code=201)
def install_bot(group_id: str, body: InstallIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    if not (body.bot_id or body.builtin_key):
        from agora.core.errors import BadRequest

        raise BadRequest("give bot_id or builtin_key")
    inst = svc.install(db, group_id, p.user_id, body.bot_id, body.builtin_key, body.config)
    return {"install_id": inst.id, "bot_id": inst.bot_id, "config": inst.config}


@router.delete("/groups/{group_id}/{bot_id}")
def uninstall_bot(group_id: str, bot_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    svc.uninstall(db, group_id, p.user_id, bot_id)
    return {"status": "removed"}
