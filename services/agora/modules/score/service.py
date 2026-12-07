"""Score: a model owner's group and a private-data owner's group meet on Neutral Ground; only an agreed,
schema-checked, numbers-only score sheet comes out, after both sign; then the ground is wiped."""
from __future__ import annotations

import json
import os
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.groups import is_member, membership, require_member

from . import ground, sheet
from .models import ScoreProposal
from .scorer import get_scorer

COUNTED = ("scored", "released", "wiped")


def max_runs_per_pair() -> int:
    return int(os.environ.get("AGORA_SCORE_MAX_RUNS_PER_PAIR", "3"))


def pair_key(a: str, b: str) -> str:
    return "|".join(sorted([a, b]))


def _sides(p: ScoreProposal) -> tuple[str, str]:
    return p.model_group_id, p.data_group_id


def get(db: Session, pid: str, user_id: str) -> ScoreProposal:
    p = db.get(ScoreProposal, pid)
    if p is None or not any(is_member(db, g, user_id) for g in _sides(p)):
        raise NotFound("score proposal not found")
    return p


def _admin_side(db: Session, p: ScoreProposal, user_id: str) -> str:
    for g in _sides(p):
        m = membership(db, g, user_id)
        if m is not None and m.role == "admin":
            return g
    raise Forbidden("group admins of either party only")


def propose(db: Session, user_id: str, model_group_id: str, data_group_id: str, title: str, metrics: list[str],
            schema: dict, visibility: str = "parties", price_minor: int = 0, currency: str = "USD") -> ScoreProposal:
    if model_group_id == data_group_id:
        raise BadRequest("two different parties are needed")
    if not (is_member(db, model_group_id, user_id) or is_member(db, data_group_id, user_id)):
        raise Forbidden("you must belong to one of the two parties")
    if visibility not in ("parties", "public"):
        raise BadRequest("visibility must be parties or public")
    if not metrics or len(metrics) > 12:
        raise BadRequest("1 to 12 metrics")
    if price_minor < 0:
        raise BadRequest("price must be >= 0")
    try:
        clean = sheet.validate_schema(schema)
    except (ValueError, TypeError) as exc:
        raise BadRequest(str(exc)) from exc
    p = ScoreProposal(model_group_id=model_group_id, data_group_id=data_group_id, proposed_by=user_id, title=title,
                      pair_key=pair_key(model_group_id, data_group_id), metrics=[str(m)[:80] for m in metrics],
                      sheet_schema=clean, visibility=visibility, price_minor=price_minor, currency=currency)
    db.add(p)
    db.flush()
    events.publish(db, "score.proposed", {"proposal_id": p.id, "model_group_id": model_group_id,
                                          "data_group_id": data_group_id})
    return p


def approve(db: Session, p: ScoreProposal, user_id: str) -> ScoreProposal:
    if p.status != "proposed":
        raise Conflict("not awaiting approval")
    side = _admin_side(db, p, user_id)
    p.approvals = {**p.approvals, side: user_id}
    if set(p.approvals) == set(_sides(p)):
        used = db.execute(select(func.count()).select_from(ScoreProposal).where(
            ScoreProposal.pair_key == p.pair_key, ScoreProposal.status.in_(COUNTED))).scalar_one()
        if used >= max_runs_per_pair():
            raise Conflict("run cap reached for this pair of parties (limits repeated probing)")
        p.status = "approved"
        _maybe_deal(db, p)
        s = ground.call(db, "open_session", p.model_group_id, p.data_group_id, p.approvals[p.model_group_id],
                        f"Score: {p.title}", {"score_proposal_id": p.id})
        p.session_id = s["session_id"]
        ground.call(db, "accept_session", p.session_id, p.approvals[p.data_group_id])
        p.status = "open"
        events.publish(db, "score.opened", {"proposal_id": p.id, "session_id": p.session_id})
    return p


def _maybe_deal(db: Session, p: ScoreProposal) -> None:
    if p.price_minor <= 0:
        return
    try:
        from agora.modules.escrow import api as escrow_api

        deal = escrow_api.create_deal(db, created_by=p.approvals[p.model_group_id], seller_id=p.approvals[p.data_group_id],
                                      title=f"Score: {p.title}", buyer_group_id=p.model_group_id,
                                      milestones=[{"amount_minor": p.price_minor, "description": "Score sheet released",
                                                   "condition": "both_sign_off"}],
                                      purpose="other", currency=p.currency)
        p.deal_id = deal["id"]
    except Exception:  # noqa: BLE001 - payment is optional; the session proceeds without it
        p.deal_id = None


def submit_manifest(db: Session, p: ScoreProposal, user_id: str, group_id: str, items: list[dict]) -> ScoreProposal:
    if p.status != "open":
        raise Conflict("session not open")
    if group_id not in _sides(p):
        raise BadRequest("group is not a party")
    require_member(db, group_id, user_id)
    ground.call(db, "submit_manifest", p.session_id, group_id, user_id, items)
    p.manifests = {**p.manifests, group_id: len(items)}
    return p


def stage_input(db: Session, p: ScoreProposal, user_id: str, group_id: str, name: str, data: bytes) -> dict:
    if p.status != "open":
        raise Conflict("session not open")
    if group_id not in _sides(p):
        raise BadRequest("group is not a party")
    return ground.call(db, "stage_input", p.session_id, group_id, user_id, name, data)


def run(db: Session, p: ScoreProposal, user_id: str) -> ScoreProposal:
    _admin_side(db, p, user_id)
    if p.status != "open":
        raise Conflict("session not open")
    if set(p.manifests) != set(_sides(p)):
        raise Conflict("both sides must seal their manifests first")
    scorer = get_scorer()
    if hasattr(scorer, "score_on_ground"):
        return _run_on_ground(db, p, user_id, scorer)
    raw = scorer.score(p.session_id or "", p.metrics, p.sheet_schema)
    try:
        clean = sheet.validate_sheet(p.sheet_schema, raw)
    except ValueError as exc:
        events.publish(db, "score.sheet_rejected", {"proposal_id": p.id})
        raise Conflict(f"score sheet rejected: {exc}") from exc
    p.sheet, p.sheet_sha256 = clean, sheet.sha256(clean)
    exp = ground.call(db, "request_export", p.session_id, user_id, f"score-sheet-{p.id}.json", p.sheet_sha256,
                      "Score sheet (numbers only)")
    p.export_id = exp["export_id"]
    p.status = "scored"
    return p


def _run_on_ground(db: Session, p: ScoreProposal, user_id: str, scorer: Any) -> ScoreProposal:
    """The scoring job runs sealed on the session's ground; the sheet is held there as a pending 2-of-2 export.
    Admins sign its hash; the numbers become visible (and are validated again) once both signed."""
    try:
        held = scorer.score_on_ground(db, p.session_id or "", user_id, p.sheet_schema)
    except Conflict:
        events.publish(db, "score.sheet_rejected", {"proposal_id": p.id})
        raise
    p.sheet, p.sheet_sha256, p.export_id = None, held["sha256"], held["export_id"]
    p.status = "scored"
    return p


def _collect_released(db: Session, p: ScoreProposal, user_id: str) -> None:
    """After both signatures: read the released sheet from the ground and check it (schema + hash)."""
    if p.sheet is not None:
        return
    try:
        _name, data = ground.ng().released_output(db, p.export_id, user_id)
        clean = sheet.validate_sheet(p.sheet_schema, json.loads(data))
        if sheet.sha256(clean) != p.sheet_sha256:
            raise ValueError("sheet does not match the signed hash")
    except (ValueError, TypeError, KeyError, Conflict, NotFound):
        events.publish(db, "score.sheet_rejected", {"proposal_id": p.id})
        return
    p.sheet = clean


def sign(db: Session, p: ScoreProposal, user_id: str) -> ScoreProposal:
    if p.status != "scored":
        raise Conflict("no sheet awaiting signatures")
    _admin_side(db, p, user_id)
    ground.call(db, "sign_export", p.export_id, user_id)
    if ground.ng().export_is_released(db, p.export_id):
        _collect_released(db, p, user_id)
        p.status = "released"
        events.publish(db, "score.released", {"proposal_id": p.id, "sheet_sha256": p.sheet_sha256,
                                              "visibility": p.visibility})
        wipe(db, p, user_id)
    return p


def wipe(db: Session, p: ScoreProposal, user_id: str) -> ScoreProposal:
    if p.session_id and p.status in ("open", "scored", "released", "approved"):
        _admin_side(db, p, user_id)
        try:
            ground.call(db, "wipe", p.session_id, user_id)
        except Conflict:
            pass  # already wiped / expired on the ground
        p.status = "wiped"
        if p.export_id and not ground.ng().export_is_released(db, p.export_id):
            p.sheet = None  # never released: the sheet is destroyed with the room
        events.publish(db, "score.wiped", {"proposal_id": p.id, "session_id": p.session_id})
    return p


def reject(db: Session, p: ScoreProposal, user_id: str) -> ScoreProposal:
    if p.status != "proposed":
        raise Conflict("not awaiting approval")
    _admin_side(db, p, user_id)
    p.status = "rejected"
    return p


def released(p: ScoreProposal) -> bool:
    return p.status in ("released", "wiped") and p.sheet is not None


def to_dict(db: Session, p: ScoreProposal, user_id: str | None) -> dict:
    is_admin = bool(user_id) and any((m := membership(db, g, user_id)) is not None and m.role == "admin"  # type: ignore[arg-type]
                                     for g in _sides(p))
    show_sheet = released(p) or (p.status == "scored" and is_admin)
    return {"id": p.id, "title": p.title, "model_group_id": p.model_group_id, "data_group_id": p.data_group_id,
            "metrics": p.metrics, "schema": p.sheet_schema, "visibility": p.visibility, "status": p.status,
            "approved_by_groups": sorted(p.approvals), "session_id": p.session_id, "manifest_counts": p.manifests,
            "sheet": p.sheet if show_sheet else None, "sheet_sha256": p.sheet_sha256 if show_sheet else None,
            "released": released(p), "price_minor": p.price_minor, "currency": p.currency, "deal_id": p.deal_id}


def public_dict(p: ScoreProposal) -> dict:
    return {"id": p.id, "title": p.title, "metrics": p.metrics, "sheet": p.sheet, "sheet_sha256": p.sheet_sha256}
