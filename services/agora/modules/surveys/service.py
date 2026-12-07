"""Survey builder, publishing (payment), targeting and member preferences. Taking: taking.py. Results: results.py."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import groups as cg
from agora.core.config import get_settings
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.notify import notify

from .models import Survey, SurveyPrefs, SurveyResponse

QUESTION_TYPES = {"single", "multi", "scale", "number", "text", "attention"}
MAX_QUESTIONS = 40
MAX_LIVE_PER_OWNER = 3
MIN_K_AGORA, MIN_K_GROUP = 5, 3
DEFAULT_K_AGORA = 10
MAX_RETENTION_DAYS = 3 * 365


def price_minor() -> int:
    """Price to post one Agora-wide survey, in minor units. Proposed default CAD 5.00 (awaiting the founder)."""
    return int(os.environ.get("AGORA_SURVEYS_PRICE_MINOR", "500"))


def ad_price_minor() -> int:
    """Price to post a survey-ad. Defaults to the survey price until the founder sets a separate one."""
    return int(os.environ.get("AGORA_SURVEYS_AD_PRICE_MINOR", str(price_minor())))


def price_currency() -> str:
    return os.environ.get("AGORA_SURVEYS_CURRENCY", "CAD")


def tag_for(survey: Survey, user_id: str) -> str:
    """Keyed, per-survey pseudonymous tag. Without the server secret a DB reader cannot link it to a user."""
    s = get_settings()
    key = (s.secrets_key or s.internal_webhook_secret).encode()
    return hmac.new(key, f"surveys:{survey.salt}:{user_id}".encode(), hashlib.sha256).hexdigest()


# ---------- validation ----------

def _check_text(*texts: str) -> None:
    try:
        from agora.modules.moderation import api as mod
    except ImportError:
        return
    for t in texts:
        if t:
            ok, reasons = mod.check_text(t)
            if not ok:
                raise BadRequest("text refused by the content filter: " + ", ".join(reasons))


def validate_questions(questions: list[dict]) -> list[dict]:
    if not questions or len(questions) > MAX_QUESTIONS:
        raise BadRequest(f"a survey needs 1 to {MAX_QUESTIONS} questions")
    out, seen = [], set()
    for i, q in enumerate(questions):
        qtype = q.get("type")
        text = str(q.get("text", "")).strip()
        if qtype not in QUESTION_TYPES:
            raise BadRequest(f"question {i + 1}: unknown type {qtype!r}")
        if not 1 <= len(text) <= 500:
            raise BadRequest(f"question {i + 1}: text must be 1 to 500 characters")
        qid = str(q.get("id") or f"q{i + 1}")
        if qid in seen:
            raise BadRequest(f"duplicate question id {qid}")
        seen.add(qid)
        clean: dict[str, Any] = {"id": qid, "type": qtype, "text": text, "required": bool(q.get("required", True))}
        if qtype in ("single", "multi", "attention"):
            opts = [str(o).strip()[:200] for o in q.get("options", []) if str(o).strip()]
            if not 2 <= len(opts) <= 12 or len(set(opts)) != len(opts):
                raise BadRequest(f"question {i + 1}: 2 to 12 distinct options")
            clean["options"] = opts
            if qtype == "attention":
                if q.get("expected") not in opts:
                    raise BadRequest(f"question {i + 1}: attention check needs an expected option")
                clean["expected"] = q["expected"]
                clean["required"] = True
        elif qtype == "scale":
            lo, hi = int(q.get("min", 1)), int(q.get("max", 5))
            if not (0 <= lo < hi <= 10):
                raise BadRequest(f"question {i + 1}: scale must be within 0..10")
            clean.update(min=lo, max=hi, labels=[str(x)[:60] for x in q.get("labels", [])][:2])
        elif qtype == "number":
            clean.update(min=q.get("min"), max=q.get("max"))
        out.append(clean)
    _check_text(*[q["text"] for q in out], *[o for q in out for o in q.get("options", [])])
    return out


def _norm_tags(xs: Any) -> list[str]:
    return sorted({str(x).strip().lower()[:80] for x in (xs or []) if str(x).strip()})[:20]


# ---------- builder ----------

def get_survey(db: Session, survey_id: str) -> Survey:
    s = db.get(Survey, survey_id)
    if s is None or s.status == "deleted":
        raise NotFound("survey not found")
    return s


def owned(db: Session, survey_id: str, user_id: str) -> Survey:
    s = get_survey(db, survey_id)
    if s.owner_id != user_id:
        raise NotFound("survey not found")  # same answer as missing: no existence oracle
    return s


def create(db: Session, owner_id: str, data: dict) -> Survey:
    audience = data.get("audience", "agora")
    if audience not in ("agora", "group"):
        raise BadRequest("audience must be agora or group")
    group_id = data.get("group_id")
    if audience == "group":
        if not group_id:
            raise BadRequest("a group poll needs group_id")
        cg.require_member(db, group_id, owner_id)
    elif group_id:
        cg.require_group_admin(db, group_id, owner_id)  # the team pays from its group wallet
    s = Survey(owner_id=owner_id, audience=audience, group_id=group_id, title="", salt=secrets.token_hex(16),
               min_k=DEFAULT_K_AGORA if audience == "agora" else MIN_K_GROUP)
    db.add(s)
    _apply(s, data)
    db.flush()
    return s


def update(db: Session, survey_id: str, owner_id: str, data: dict) -> Survey:
    s = owned(db, survey_id, owner_id)
    if s.status != "draft":
        raise Conflict("only drafts can be edited")
    _apply(s, data)
    db.flush()
    return s


def _apply(s: Survey, data: dict) -> None:
    if "title" in data:
        s.title = str(data["title"]).strip()[:200]
    if "description" in data:
        s.description = str(data["description"] or "")[:5000]
    if "questions" in data:
        s.questions = validate_questions(list(data["questions"] or []))
    if "targeting" in data:
        t = data["targeting"] or {}
        s.targeting = {"fields": _norm_tags(t.get("fields")), "topics": _norm_tags(t.get("topics"))}
    if "consent_text" in data:
        s.consent_text = str(data["consent_text"] or "")[:10000]
    if "ethics" in data:
        e = data["ethics"] or {}
        s.ethics = {k: str(e.get(k) or "")[:300] for k in ("board", "protocol_id", "contact", "institution")}
        s.ethics["approved"] = bool(e.get("approved"))
    if "raw_export" in data:
        s.raw_export = bool(data["raw_export"])
    if "retention_days" in data:
        s.retention_days = max(1, min(int(data["retention_days"]), MAX_RETENTION_DAYS))
    if "sponsored" in data:
        if data["sponsored"] and s.audience != "agora":
            raise BadRequest("only Agora-wide surveys can be sponsored")
        s.sponsored = bool(data["sponsored"])
    if "sponsor_name" in data:
        s.sponsor_name = str(data["sponsor_name"] or "").strip()[:200]
    if "min_k" in data:
        floor = MIN_K_AGORA if s.audience == "agora" else MIN_K_GROUP
        s.min_k = max(floor, min(int(data["min_k"]), 100))
    _check_text(s.title, s.description, s.consent_text, s.sponsor_name)


def _validate_for_publish(s: Survey) -> None:
    if len(s.title) < 3 or not s.questions:
        raise BadRequest("add a title and at least one question first")
    if s.audience == "agora":
        if len(s.consent_text.strip()) < 30:
            raise BadRequest("Agora-wide surveys need consent text (what it is for, who sees what, how to withdraw)")
        if s.ethics.get("approved") and not (s.ethics.get("board") and s.ethics.get("protocol_id")):
            raise BadRequest("an ethics approval needs the board name and protocol id")
        if s.sponsored and len(s.sponsor_name) < 2:
            raise BadRequest("a sponsored survey must name its sponsor")


def publish(db: Session, survey_id: str, owner_id: str) -> dict:
    s = owned(db, survey_id, owner_id)
    if s.status != "draft":
        raise Conflict("survey is not a draft")
    _validate_for_publish(s)
    live = db.execute(select(func.count()).select_from(Survey).where(
        Survey.owner_id == owner_id, Survey.status == "live")).scalar_one()
    if live >= MAX_LIVE_PER_OWNER:
        raise Conflict(f"at most {MAX_LIVE_PER_OWNER} live surveys at a time")
    if s.audience == "agora" and not s.paid:
        pending = _take_payment(db, s, owner_id)
        if pending:
            return pending  # route answers 402; the checkout row is committed so the webhook can find it
    if s.sponsored:
        s.status, s.review_status = "in_review", "pending"  # Agora reviews every ad before it goes live
        db.flush()
        return {"status": "in_review", "survey_id": s.id}
    go_live(s)
    if s.audience == "group":
        for uid in cg.member_ids(db, s.group_id, humans_only=True):
            if uid != owner_id:
                notify(db, uid, "surveys.group_poll", "New anonymous poll in your group", s.title,
                       {"survey_id": s.id, "group_id": s.group_id})
    db.flush()
    return {"status": "live", "survey_id": s.id, "closes_at": s.closes_at.isoformat()}


def go_live(s: Survey) -> None:
    now = utcnow()
    s.status, s.opens_at, s.closes_at = "live", now, now + timedelta(days=s.duration_days)


def _take_payment(db: Session, s: Survey, owner_id: str) -> dict | None:
    """Charge the payer's wallet. None when paid; otherwise a payment_required dict with a hosted checkout."""
    amount = ad_price_minor() if s.sponsored else price_minor()
    s.price_minor, s.currency = amount, price_currency()
    if amount <= 0:
        s.paid = True
        return None
    try:
        from agora.modules.payments import api as pay
    except ImportError as exc:
        raise HTTPException(status_code=503, detail="billing is not available yet") from exc
    if s.group_id:
        cg.require_group_admin(db, s.group_id, owner_id)
        wallet = pay.get_or_create_wallet(db, "group", s.group_id, s.currency)
    else:
        wallet = pay.get_or_create_wallet(db, "user", owner_id, s.currency)
    s.payer_wallet_id = wallet["wallet_id"]
    if pay.charge_wallet(db, wallet["wallet_id"], amount, f"Survey posting: {s.id}", f"surveys:publish:{s.id}"):
        s.paid = True
        return None
    shortfall = amount - max(0, wallet["balance_minor"])
    checkout = pay.create_checkout(db, wallet["wallet_id"], owner_id, shortfall, "card")
    db.flush()
    return {"status": "payment_required", "survey_id": s.id,
            "message": "top up to publish; publish again once the payment clears",
            "price_minor": amount, "currency": s.currency, "shortfall_minor": shortfall,
            "checkout": {"checkout_id": checkout.get("checkout_id"), "url": checkout.get("url")}}


def close(db: Session, survey_id: str, owner_id: str) -> Survey:
    s = owned(db, survey_id, owner_id)
    if s.status not in ("live", "paused", "in_review"):
        raise Conflict("survey is not open")
    s.status, s.closes_at = "closed", utcnow()
    db.flush()
    return s


def delete(db: Session, survey_id: str, owner_id: str) -> None:
    """Owner erases the survey and every answer, at any time (research data deletion)."""
    s = owned(db, survey_id, owner_id)
    erase(db, s)


def erase(db: Session, s: Survey) -> None:
    for r in db.execute(select(SurveyResponse).where(SurveyResponse.survey_id == s.id)).scalars():
        db.delete(r)
    from .models import SurveyComment, SurveyReaction, SurveyReport, SurveyStart
    for model in (SurveyStart, SurveyReport, SurveyReaction, SurveyComment):
        for r in db.execute(select(model).where(model.survey_id == s.id)).scalars():
            db.delete(r)
    db.delete(s)
    db.flush()


# ---------- targeting ----------

def interests_of(db: Session, user_id: str) -> set[str]:
    tags: set[str] = set()
    try:
        from agora.modules.matching import api as m
        tags |= {f.lower() for f in m.fields_of(db, user_id)}
    except Exception:  # noqa: BLE001, S110 - matching missing: rely on profile + prefs
        pass
    try:
        from agora.modules.profile import api as p
        prof = p.get_profile(db, user_id) or {}
        for key in ("fields", "topics", "methods"):
            tags |= {str(x).lower() for x in prof.get(key) or []}
    except Exception:  # noqa: BLE001, S110
        pass
    pref = prefs_row(db, user_id)
    if pref:
        tags |= {str(x).lower() for x in pref.interests or []}
    return tags


def matches(db: Session, s: Survey, user_id: str) -> bool:
    wanted = set(s.targeting.get("fields", [])) | set(s.targeting.get("topics", []))
    return not wanted or bool(wanted & interests_of(db, user_id))


def reach_estimate(db: Session, survey_id: str, owner_id: str) -> dict:
    """Coarse bucket only, so an owner cannot count or single out members by narrowing the targeting."""
    s = owned(db, survey_id, owner_id)
    ids = db.execute(select(SurveyPrefs.user_id).where(SurveyPrefs.opted_in.is_(True))).scalars().all()
    n = sum(1 for uid in ids if uid != owner_id and matches(db, s, uid))
    bucket = "fewer than 25" if n < 25 else "25 to 100" if n < 100 else "100 to 500" if n < 500 else "500 or more"
    return {"survey_id": s.id, "reach": bucket}


# ---------- prefs ----------

def prefs_row(db: Session, user_id: str) -> SurveyPrefs | None:
    return db.execute(select(SurveyPrefs).where(SurveyPrefs.user_id == user_id)).scalar_one_or_none()


def set_prefs(db: Session, user_id: str, opted_in: bool | None, interests: list[str] | None,
              show_sponsored: bool | None = None) -> dict:
    row = prefs_row(db, user_id)
    if row is None:
        row = SurveyPrefs(user_id=user_id, opted_in=False, interests=[])
        db.add(row)
    if opted_in is not None:
        row.opted_in = bool(opted_in)
    if interests is not None:
        row.interests = _norm_tags(interests)
    if show_sponsored is not None:
        row.show_sponsored = bool(show_sponsored)
    db.flush()
    return get_prefs(db, user_id)


def get_prefs(db: Session, user_id: str) -> dict:
    row = prefs_row(db, user_id)
    return {"opted_in": bool(row and row.opted_in), "interests": (row.interests if row else []),
            "show_sponsored": bool(row.show_sponsored) if row else True}


def require_unblocked(db: Session, s: Survey, user_id: str) -> None:
    try:
        from agora.modules.moderation import api as mod
    except ImportError:
        return
    if mod.is_blocked(db, s.owner_id, user_id):
        raise NotFound("survey not found")


def forbid_agent(is_agent: bool) -> None:
    if is_agent:
        raise Forbidden("AI agents cannot do this")
