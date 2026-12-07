"""Grant Shelf logic. Never decrypts: documents arrive encrypted from the lender's client and keys are wrapped to the
borrower's vault public key by the lender's client."""
from __future__ import annotations

import base64
import binascii
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.ids import new_id, utcnow
from agora.core.notify import notify

from .models import GrantAccess, GrantApplication, GrantDoc, GrantLoan

PARTS = ("full_text", "aims_page", "reviewer_summary")
SCOPES = ("everyone", "connections", "field", "career_stage")
MAX_LOAN_DAYS = 30
MAX_PENDING_REQUESTS_PER_DAY = 5
MAX_B64 = 14_000_000
HEX64 = re.compile(r"^[0-9a-f]{64}$")

REDACTION_CHECKLIST = [
    "Remove or black out personal data: names of staff, students and referees you are not entitled to share, emails, phone numbers.",
    "Remove salaries, personal budget lines and any employment or immigration details.",
    "Remove confidential partner, industry or unpublished third-party data you do not own.",
    "Check the funder's terms: some funders treat applications and reviews as confidential. You are responsible for lending only what you may.",
    "Remove reviewer names or anything that identifies a reviewer.",
    "Do not lend text you do not want copied: borrowers agree not to reuse it, but a screenshot cannot be prevented.",
]
TERMS = [
    "Use this application only to learn how a successful or unsuccessful application was written.",
    "Do not redistribute, copy, photograph or share it in any form.",
    "Do not reuse its text, figures or ideas in your own submissions.",
    "Access expires and can be revoked at any time; it is logged and watermarked with your loan id.",
]
NOTICE = ("Agora does not provide legal advice. Whether you may lend a document depends on the funder's confidentiality "
          "terms and your institution's rules. View-only and the watermark are enforced by honest clients only.")


def aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


def _lazy(mod: str):
    try:
        return __import__(f"agora.modules.{mod}", fromlist=["api"]).api
    except Exception:  # noqa: BLE001
        return None


def is_blocked(db: Session, a: str, b: str) -> bool:
    mod = _lazy("moderation")
    return bool(mod and mod.is_blocked(db, a, b))


def _check_b64(s: str, name: str) -> None:
    try:
        base64.b64decode(s, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"{name} must be base64") from exc


def check_envelope(env: Any) -> None:
    if not isinstance(env, dict) or env.get("v") != 1 or not all(isinstance(env.get(k), str) for k in ("epk", "nonce", "ct")):
        raise ValueError("wrapped key must be an agora-vault/v1 envelope {v, epk, nonce, ct}")


def create_application(db: Session, lender_id: str, d: dict) -> GrantApplication:
    audience = d.get("audience") or {"scope": "everyone"}
    if audience.get("scope") not in SCOPES:
        raise ValueError(f"audience.scope must be one of {', '.join(SCOPES)}")
    app = GrantApplication(lender_id=lender_id, funder=d["funder"], scheme=d["scheme"], year=d["year"], field=d["field"],
                           outcome=d["outcome"], score_band=d.get("score_band"), audience=audience)
    db.add(app)
    db.flush()
    return app


def put_doc(db: Session, app: GrantApplication, part: str, d: dict) -> GrantDoc:
    if part not in PARTS:
        raise ValueError(f"part must be one of {', '.join(PARTS)}")
    if not d.get("redaction_confirmed"):
        raise ValueError("confirm the redaction checklist before uploading")
    sha = d["sha256"].lower()
    if not HEX64.match(sha):
        raise ValueError("sha256 must be 64 hex characters")
    if len(d["ciphertext"]) > MAX_B64:
        raise ValueError("document too large")
    _check_b64(d["ciphertext"], "ciphertext")
    _check_b64(d["nonce"], "nonce")
    check_envelope(d["owner_wrapped_key"])
    doc = db.execute(select(GrantDoc).where(GrantDoc.application_id == app.id, GrantDoc.part == part)).scalar_one_or_none()
    if doc is None:
        doc = GrantDoc(application_id=app.id, part=part)
        db.add(doc)
    doc.ciphertext, doc.nonce, doc.owner_wrapped_key, doc.sha256 = d["ciphertext"], d["nonce"], d["owner_wrapped_key"], sha
    doc.redaction_confirmed_at = utcnow()
    seal = _lazy("seal")
    if seal:
        try:
            doc.seal_id = seal.seal_hash(db, app.lender_id, sha, "grantshelf_doc", {"application_id": app.id, "part": part})["seal_id"]
        except Exception:  # noqa: BLE001
            doc.seal_id = None
    db.flush()
    return doc


def parts_of(db: Session, app_id: str) -> list[str]:
    return sorted(db.execute(select(GrantDoc.part).where(GrantDoc.application_id == app_id)).scalars())


def lender_badge(db: Session, lender_id: str) -> dict | None:
    prof = _lazy("profile")
    return prof.persona_for(db, lender_id) if prof else None  # pen name and badges only; never the real identity


def app_meta(db: Session, a: GrantApplication, own: bool = False) -> dict:
    d = {"id": a.id, "funder": a.funder, "scheme": a.scheme, "year": a.year, "field": a.field, "outcome": a.outcome,
         "score_band": a.score_band, "offers": parts_of(db, a.id), "audience": a.audience, "status": a.status}
    d["lender"] = {"user_id": a.lender_id} if own else lender_badge(db, a.lender_id)
    return d


def eligible(db: Session, a: GrantApplication, borrower_id: str) -> bool:
    if a.status != "active" or a.lender_id == borrower_id or is_blocked(db, a.lender_id, borrower_id):
        return False
    prof_api = _lazy("profile")
    prof = (prof_api.get_profile(db, borrower_id) if prof_api else None)
    if not prof:  # a borrower needs a profile (verified peers only)
        return False
    scope = (a.audience or {}).get("scope", "everyone")
    if scope == "connections":
        req = _lazy("requests")
        return bool(req and req.are_connected(db, a.lender_id, borrower_id))
    if scope == "field":
        wanted = {f.lower() for f in (a.audience.get("fields") or [a.field])}
        return bool(wanted & {f.lower() for f in prof.get("fields") or []})
    if scope == "career_stage":
        return prof.get("career_stage") in (a.audience.get("career_stages") or [])
    return True


def search(db: Session, borrower_id: str, funder: str = "", scheme: str = "", field: str = "", year: int | None = None) -> list[dict]:
    q = select(GrantApplication).where(GrantApplication.status == "active", GrantApplication.lender_id != borrower_id)
    for col, val in ((GrantApplication.funder, funder), (GrantApplication.scheme, scheme), (GrantApplication.field, field)):
        if val:
            q = q.where(col.ilike(f"%{val[:100]}%"))
    if year:
        q = q.where(GrantApplication.year == year)
    out = []
    for a in db.execute(q.order_by(GrantApplication.year.desc()).limit(200)).scalars():
        if parts_of(db, a.id) and eligible(db, a, borrower_id):
            out.append(app_meta(db, a))
    return out[:50]


def borrower_card(db: Session, borrower_id: str) -> dict:
    prof_api = _lazy("profile")
    prof = (prof_api.get_profile(db, borrower_id) if prof_api else None) or {}
    return {"persona": prof_api.persona_for(db, borrower_id) if prof_api else None,
            "fields": prof.get("fields") or [], "career_stage": prof.get("career_stage")}


def request_loan(db: Session, a: GrantApplication, borrower_id: str, part: str, message: str) -> GrantLoan:
    if part not in parts_of(db, a.id) or not eligible(db, a, borrower_id):
        raise LookupError("application not available")
    live = db.execute(select(GrantLoan).where(GrantLoan.application_id == a.id, GrantLoan.borrower_id == borrower_id,
                                              GrantLoan.part == part, GrantLoan.status.in_(("requested", "approved")))).scalars().all()
    if any(x.status == "requested" or loan_state(x) == "active" for x in live):
        raise HTTPException(status_code=409, detail="you already have a request or loan for this")
    day = utcnow() - timedelta(days=1)
    n = len(db.execute(select(GrantLoan.id).where(GrantLoan.borrower_id == borrower_id, GrantLoan.created_at > day)).all())
    if n >= MAX_PENDING_REQUESTS_PER_DAY:
        raise HTTPException(status_code=429, detail="too many loan requests today")
    loan = GrantLoan(application_id=a.id, lender_id=a.lender_id, borrower_id=borrower_id, part=part, message=message)
    db.add(loan)
    db.flush()
    notify(db, a.lender_id, "grantshelf.request", "Someone asked to borrow your application",
           "Open the Grant Shelf to review their verified profile.", {"loan_id": loan.id})
    events.publish(db, "grantshelf.requested", {"loan_id": loan.id, "application_id": a.id})
    return loan


def loan_state(loan: GrantLoan, now: datetime | None = None) -> str:
    if loan.status != "approved":
        return loan.status
    if loan.revoked_at:
        return "revoked"
    return "expired" if aware(loan.expires_at) <= (now or utcnow()) else "active"  # type: ignore[operator]


def loan_dict(db: Session, loan: GrantLoan, viewer: str) -> dict:
    a = db.get(GrantApplication, loan.application_id)
    d = {"id": loan.id, "application": app_meta(db, a, own=viewer == loan.lender_id) if a else None, "part": loan.part,
         "state": loan_state(loan), "message": loan.message, "terms_accepted": bool(loan.terms_accepted_at),
         "expires_at": aware(loan.expires_at).isoformat() if loan.expires_at else None, "thanked": loan.thanked}
    if viewer == loan.lender_id:
        d["borrower"] = borrower_card(db, loan.borrower_id)
        d["watermark_id"] = loan.watermark_id
    else:
        d["terms"] = TERMS
        d["watermark_id"] = loan.watermark_id
    return d


def approve(db: Session, loan: GrantLoan, wrapped_key: dict, hours: int) -> GrantLoan:
    if loan.status != "requested":
        raise HTTPException(status_code=409, detail="request is not pending")
    check_envelope(wrapped_key)
    if hours < 1 or hours > MAX_LOAN_DAYS * 24:
        raise ValueError(f"loan must last 1 hour to {MAX_LOAN_DAYS} days")
    vault = _lazy("vault")
    if vault is None or vault.public_key(db, loan.borrower_id) is None:
        raise ValueError("borrower has not registered a vault key")
    loan.status, loan.wrapped_key = "approved", wrapped_key
    loan.expires_at, loan.watermark_id = utcnow() + timedelta(hours=hours), new_id("gwm")
    db.flush()
    notify(db, loan.borrower_id, "grantshelf.approved", "Your loan request was approved",
           "Accept the terms to open it. View-only, watermarked, expiring.", {"loan_id": loan.id})
    return loan


def log(db: Session, loan_id: str, user_id: str, action: str) -> None:
    db.add(GrantAccess(loan_id=loan_id, user_id=user_id, action=action))
    db.flush()


def open_loan(db: Session, loan: GrantLoan, user_id: str) -> dict:
    state = loan_state(loan)
    if state != "active" or is_blocked(db, loan.lender_id, user_id):
        log(db, loan.id, user_id, f"denied_{state if state != 'active' else 'blocked'}")
        raise PermissionError(f"loan is {state if state != 'active' else 'unavailable'}")
    if not loan.terms_accepted_at:
        log(db, loan.id, user_id, "denied_terms")
        raise ValueError("accept the terms first")
    doc = db.execute(select(GrantDoc).where(GrantDoc.application_id == loan.application_id, GrantDoc.part == loan.part)).scalar_one_or_none()
    if doc is None:
        raise LookupError("document withdrawn")
    log(db, loan.id, user_id, "view")
    return {"loan_id": loan.id, "part": loan.part, "ciphertext": doc.ciphertext, "nonce": doc.nonce, "sha256": doc.sha256,
            "wrapped_key": loan.wrapped_key, "view_only": True, "watermark_id": loan.watermark_id,
            "expires_at": aware(loan.expires_at).isoformat(),  # type: ignore[union-attr]
            "notice": "View-only. Render the watermark id and your name on every page; no copy, export or screenshots. "
                      "Your access is logged."}


def withdraw(db: Session, a: GrantApplication) -> None:
    a.status = "withdrawn"
    for d in db.execute(select(GrantDoc).where(GrantDoc.application_id == a.id)).scalars().all():
        db.delete(d)
    for loan in db.execute(select(GrantLoan).where(GrantLoan.application_id == a.id)).scalars():
        if loan.status in ("requested", "approved"):
            loan.status, loan.revoked_at = "revoked", utcnow()
    db.flush()
