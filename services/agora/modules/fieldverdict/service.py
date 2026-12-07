"""Field Verdict: ranking of AI models per field, from blind votes by verified practitioners on private questions."""
from __future__ import annotations

import os
import random
from datetime import timedelta

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import User

from . import rating
from .models import Answer, ConflictDeclaration, FVModel, Matchup, Question

DECOY = "__decoy__"
_runner_overrides: dict[str, object] = {}


def _cfg(name: str, default: int) -> int:
    return int(os.environ.get(f"AGORA_FIELDVERDICT_{name}", str(default)))


def norm_field(f: str) -> str:
    return " ".join(f.strip().lower().split())[:80]


# ---- encryption at rest (questions and answers never published) ----
def _key() -> bytes:
    raw = os.environ.get("AGORA_FIELDVERDICT_MASTER_KEY", "").encode()
    if not raw:
        from agora.core.config import get_settings

        raw = ("dev-fieldverdict|" + get_settings().internal_webhook_secret).encode()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"agora-fieldverdict", info=b"v1").derive(raw)


def _enc(text: str, aad: str) -> tuple[bytes, bytes]:
    nonce = os.urandom(12)
    return nonce, AESGCM(_key()).encrypt(nonce, text.encode(), aad.encode())


def _dec(nonce: bytes, ct: bytes, aad: str) -> str:
    return AESGCM(_key()).decrypt(nonce, ct, aad.encode()).decode()


# ---- verification and conflicts ----
def verified_fields(db: Session, user_id: str) -> set[str]:
    """Fields evidenced by the user's papers (integrations.works_for topics) or profile badges."""
    out: set[str] = set()
    try:
        from agora.modules.integrations import api as integ

        for w in integ.works_for(db, user_id):
            for t in w.get("topics") or []:
                if t.get("field"):
                    out.add(norm_field(t["field"]))
    except Exception:  # noqa: BLE001, S110 - evidence source unavailable: fewer verified fields
        pass
    try:
        from agora.modules.profile import api as profile_api

        persona = profile_api.persona_for(db, user_id) or {}
        for b in persona.get("badges") or []:
            if isinstance(b, str) and b.lower().startswith("field:"):
                out.add(norm_field(b.split(":", 1)[1]))
    except Exception:  # noqa: BLE001, S110 - evidence source unavailable: fewer verified fields
        pass
    return out


def require_practitioner(db: Session, user_id: str, field: str) -> None:
    if norm_field(field) not in verified_fields(db, user_id):
        raise Forbidden("only practitioners verified in this field")


def conflicted_vendors(db: Session, user_id: str) -> set[str]:
    declared = {c.vendor.lower() for c in db.execute(select(ConflictDeclaration).where(
        ConflictDeclaration.user_id == user_id)).scalars()}
    user = db.get(User, user_id)
    domain = (user.email or "").rsplit("@", 1)[-1].lower() if user and user.email else ""
    if domain:
        for m in db.execute(select(FVModel)).scalars():
            if domain in [d.lower() for d in m.vendor_domains or []]:
                declared.add(m.vendor.lower())
    return declared


def declare_conflict(db: Session, user_id: str, vendor: str) -> None:
    db.add(ConflictDeclaration(user_id=user_id, vendor=vendor.strip()[:120]))
    db.flush()


# ---- questions ----
def contribute(db: Session, user_id: str, field: str, text: str, is_gold: bool = False, decoy: str = "") -> Question:
    field = norm_field(field)
    require_practitioner(db, user_id, field)
    if not text.strip():
        raise BadRequest("question text required")
    if is_gold and not decoy.strip():
        raise BadRequest("a gold question needs a clearly wrong decoy answer")
    q = Question(owner_id=user_id, field=field, nonce=b"", ciphertext=b"", is_gold=is_gold,
                 retire_at=utcnow() + timedelta(days=_cfg("RETIRE_DAYS", 90)))
    db.add(q)
    db.flush()
    q.nonce, q.ciphertext = _enc(text[:8000], q.id)
    if is_gold:
        a = Answer(question_id=q.id, model_id=DECOY, nonce=b"", ciphertext=b"")
        db.add(a)
        db.flush()
        a.nonce, a.ciphertext = _enc(decoy[:8000], a.id)
    return q


def retire_due(db: Session, now=None) -> int:
    now = now or utcnow()
    n = 0
    for q in db.execute(select(Question).where(Question.status == "active")).scalars():
        ra = q.retire_at if q.retire_at.tzinfo else q.retire_at.replace(tzinfo=now.tzinfo)
        if ra <= now:
            q.status, n = "retired", n + 1
    return n


# ---- answers ----
def set_runner_override(provider: str, runner: object | None) -> None:
    if runner is None:
        _runner_overrides.pop(provider, None)
    else:
        _runner_overrides[provider] = runner


def _runner(db: Session, provider: str):
    from .runners import is_fake, llm_runner

    if provider in _runner_overrides:
        return _runner_overrides[provider]
    if is_fake(provider):
        from agora.core.config import get_settings

        if get_settings().is_production:
            raise Conflict("fake model providers are for dev and tests only")
        from agora.modules.houseexam import api as he

        return he.FakeRunner(default="(no answer)")
    if provider.startswith("builtin:"):
        from agora.modules.houseexam import api as he

        return he.BuiltinTierRunner(db, None, None, provider.split(":", 1)[1])  # type: ignore[arg-type]
    return llm_runner(provider, db)  # gateway budget, rate limit and "agents" kill switch apply


def collect_answers(db: Session, field: str) -> int:
    """Each active zero-retention model answers each active question it has not answered. Questions are only
    ever sent to providers whose terms say no training and no retention (`zero_retention`)."""
    field = norm_field(field)
    models = list(db.execute(select(FVModel).where(FVModel.active.is_(True), FVModel.zero_retention.is_(True))).scalars())
    qs = list(db.execute(select(Question).where(Question.field == field, Question.status == "active")).scalars())
    made = 0
    for q in qs:
        have = set(db.execute(select(Answer.model_id).where(Answer.question_id == q.id)).scalars())
        text = _dec(q.nonce, q.ciphertext, q.id)
        for m in models:
            if m.id in have:
                continue
            out = _runner(db, m.provider).answer(text)  # type: ignore[attr-defined]
            a = Answer(question_id=q.id, model_id=m.id, nonce=b"", ciphertext=b"")
            db.add(a)
            db.flush()
            a.nonce, a.ciphertext = _enc(str(out)[:8000], a.id)
            made += 1
    return made


# ---- matchups and votes ----
def next_matchup(db: Session, user_id: str, field: str, include_own: bool = False, rng: random.Random | None = None) -> dict:
    field = norm_field(field)
    require_practitioner(db, user_id, field)
    rng = rng or random.Random()
    bad = conflicted_vendors(db, user_id)
    vendor_of = {m.id: m.vendor.lower() for m in db.execute(select(FVModel)).scalars()}
    done = {(mu.question_id, frozenset((mu.left_answer_id, mu.right_answer_id))) for mu in db.execute(
        select(Matchup).where(Matchup.voter_id == user_id)).scalars()}
    qs = [q for q in db.execute(select(Question).where(Question.field == field, Question.status == "active")).scalars()
          if include_own or q.owner_id != user_id]
    rng.shuffle(qs)
    for q in qs:
        answers = [a for a in db.execute(select(Answer).where(Answer.question_id == q.id)).scalars()
                   if a.model_id == DECOY or vendor_of.get(a.model_id, "") not in bad]
        real = [a for a in answers if a.model_id != DECOY]
        decoys = [a for a in answers if a.model_id == DECOY]
        cands = ([(r, d) for r in real for d in decoys] if q.is_gold else
                 [(x, y) for i, x in enumerate(real) for y in real[i + 1:]])
        cands = [c for c in cands if (q.id, frozenset((c[0].id, c[1].id))) not in done]
        if not cands:
            continue
        left, right = rng.choice(cands)
        if rng.random() < 0.5:
            left, right = right, left
        mu = Matchup(voter_id=user_id, field=field, question_id=q.id, left_answer_id=left.id, right_answer_id=right.id,
                     left_model_id=left.model_id, right_model_id=right.model_id, is_gold=q.is_gold)
        db.add(mu)
        db.flush()
        return {"matchup_id": mu.id, "field": field, "question": _dec(q.nonce, q.ciphertext, q.id),
                "answer_a": _dec(left.nonce, left.ciphertext, left.id),
                "answer_b": _dec(right.nonce, right.ciphertext, right.id)}
    raise NotFound("no matchup available in this field right now")


def vote(db: Session, user_id: str, matchup_id: str, choice: str) -> Matchup:
    mu = db.get(Matchup, matchup_id)
    if mu is None or mu.voter_id != user_id:
        raise NotFound("matchup not found")
    if mu.choice is not None:
        raise Conflict("already voted")
    if choice not in ("A", "B", "tie"):
        raise BadRequest("choice must be A, B or tie")
    vendor_of = {m.id: m.vendor.lower() for m in db.execute(select(FVModel)).scalars()}
    if {vendor_of.get(mu.left_model_id), vendor_of.get(mu.right_model_id)} & conflicted_vendors(db, user_id):
        raise Forbidden("conflict of interest: you cannot vote on this vendor's models")
    mu.choice = choice
    if mu.is_gold:
        decoy_side = "A" if mu.left_model_id == DECOY else "B"
        mu.gold_passed = choice not in (decoy_side, "tie")
    events.publish(db, "fieldverdict.voted", {"field": mu.field})
    return mu


def voter_quality(db: Session, field: str) -> dict[str, float]:
    stats: dict[str, list[bool]] = {}
    for mu in db.execute(select(Matchup).where(Matchup.field == field, Matchup.is_gold.is_(True),
                                               Matchup.choice.is_not(None))).scalars():
        stats.setdefault(mu.voter_id, []).append(bool(mu.gold_passed))
    return {v: sum(s) / len(s) for v, s in stats.items()}


def leaderboard(db: Session, field: str) -> dict:
    field = norm_field(field)
    quality = voter_quality(db, field)
    min_gold, min_q = _cfg("MIN_GOLD", 3), _cfg("MIN_GOLD_PASS_PCT", 70) / 100
    rows = list(db.execute(select(Matchup).where(Matchup.field == field, Matchup.is_gold.is_(False),
                                                 Matchup.choice.is_not(None))).scalars())
    gold_counts: dict[str, int] = {}
    for mu in db.execute(select(Matchup).where(Matchup.field == field, Matchup.is_gold.is_(True),
                                               Matchup.choice.is_not(None))).scalars():
        gold_counts[mu.voter_id] = gold_counts.get(mu.voter_id, 0) + 1
    excluded = {v for v, q in quality.items() if gold_counts.get(v, 0) >= min_gold and q < min_q}
    votes, voters_by_model, n_by_model = [], {}, {}
    for mu in rows:
        if mu.voter_id in excluded:
            continue
        s = {"A": 1.0, "B": 0.0, "tie": 0.5}[mu.choice or "tie"]
        votes.append((mu.left_model_id, mu.right_model_id, s))
        for m in (mu.left_model_id, mu.right_model_id):
            voters_by_model.setdefault(m, set()).add(mu.voter_id)
            n_by_model[m] = n_by_model.get(m, 0) + 1
    voters = {mu.voter_id for mu in rows if mu.voter_id not in excluded}
    out = {"field": field, "voters": len(voters), "votes": len(votes), "published": False, "models": [],
           "min_voters": _cfg("MIN_VOTERS", 30), "min_votes_per_model": _cfg("MIN_VOTES", 30)}
    if len(voters) < out["min_voters"]:
        return out
    scores, ci = rating.fit(votes), rating.bootstrap(votes)
    models = {m.id: m for m in db.execute(select(FVModel)).scalars()}
    ranked = [m for m in scores if n_by_model.get(m, 0) >= out["min_votes_per_model"]
              and len(voters_by_model.get(m, ())) >= min(5, out["min_voters"])]
    ranked.sort(key=lambda m: -scores[m])
    out["published"] = True
    out["models"] = [{"rank": i + 1, "model": models[m].label if m in models else m,
                      "vendor": models[m].vendor if m in models else "", "rating": round(scores[m]),
                      "ci": [round(ci.get(m, (scores[m], scores[m]))[0]), round(ci.get(m, (scores[m], scores[m]))[1])],
                      "votes": n_by_model[m]} for i, m in enumerate(ranked)]
    return out
