"""Idea Market logic: seal -> teaser -> prior art + expert scores -> match -> both sign -> reveal -> Deal Card.

Invariant: `full_text` leaves this module only through `read_full_text`, which admits the owner and a builder
whose match is `signed` (both humans signed the Idea Agreement). Every builder read is logged."""
from __future__ import annotations

import hashlib
import logging
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from agora.core import crypto, events
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.notify import notify

from . import priorart, terms
from .models import Idea, IdeaMatch, IdeaReveal, IdeaScore

log = logging.getLogger("agora.ideamarket")
OVERLAP_QUESTION = "Does the second party's material already describe the same core idea as the first party's?"


def _moderation() -> Any | None:
    try:
        from agora.modules.moderation import api
        return api
    except ImportError:
        return None


def _escrow() -> Any | None:
    try:
        from agora.modules.escrow import api
        return api
    except ImportError:
        return None


def _referee() -> Any | None:
    try:
        from agora.modules.referee import api
        return api
    except ImportError:
        return None


def _blocked(db: Session, a: str, b: str) -> bool:
    mod = _moderation()
    try:
        return bool(mod and mod.is_blocked(db, a, b))
    except Exception:  # moderation failure must not open a path: treat as blocked
        log.exception("moderation.is_blocked failed")
        return True


def _seal(db: Session, owner_id: str, sha: str) -> str:
    try:
        from agora.modules.seal import api as seal
    except ImportError:
        return f"local-sha256:{sha[:32]}"
    return str(seal.seal_hash(db, owner_id, sha, "ideamarket.idea", {"module": "ideamarket"})["seal_id"])


def create_idea(db: Session, owner_id: str, title: str, teaser: str, full_text: str, fields: list[str],
                raw_terms: dict | None) -> Idea:
    mod = _moderation()
    if mod is not None:
        ok, reasons = mod.check_text(f"{title}\n{teaser}")
        if not ok:
            raise BadRequest("teaser rejected by the content filter: " + ", ".join(reasons))
    clean_terms = terms.normalize(raw_terms)
    sha = hashlib.sha256(full_text.encode()).hexdigest()
    idea = Idea(owner_id=owner_id, title=title.strip(), teaser=teaser.strip(),
                full_text_enc=crypto.seal_secret(full_text),
                fields=sorted({f.strip() for f in fields if f.strip()})[:12], terms=clean_terms, sha256=sha,
                seal_id=_seal(db, owner_id, sha))
    db.add(idea)
    db.flush()
    events.publish(db, "ideamarket.idea_sealed", {"idea_id": idea.id, "owner_id": owner_id, "seal_id": idea.seal_id})
    return idea


def get_idea(db: Session, idea_id: str, viewer_id: str) -> Idea:
    idea = db.get(Idea, idea_id)
    if idea is None or (idea.owner_id != viewer_id and (idea.status == "withdrawn" or
                                                         _blocked(db, idea.owner_id, viewer_id))):
        raise NotFound("idea not found")
    return idea


def list_ideas(db: Session, viewer_id: str, field: str | None = None, mine: bool = False) -> list[Idea]:
    q = select(Idea).order_by(Idea.created_at.desc())
    q = q.where(Idea.owner_id == viewer_id) if mine else q.where(Idea.status != "withdrawn")
    rows = list(db.execute(q.limit(500)).scalars())
    if field:
        rows = [r for r in rows if field.strip().lower() in {f.lower() for f in r.fields or []}]
    if not mine:
        mod = _moderation()
        hidden = mod.blocked_ids(db, viewer_id) if mod is not None else set()
        rows = [r for r in rows if r.owner_id not in hidden]
    return rows[:100]


def withdraw(db: Session, idea_id: str, owner_id: str) -> Idea:
    idea = get_idea(db, idea_id, owner_id)
    if idea.owner_id != owner_id:
        raise NotFound("idea not found")
    idea.status = "withdrawn"
    db.flush()
    return idea


def signed_match(db: Session, idea_id: str, builder_id: str) -> IdeaMatch | None:
    return db.execute(select(IdeaMatch).where(IdeaMatch.idea_id == idea_id, IdeaMatch.builder_id == builder_id,
                                              IdeaMatch.status == "signed")).scalars().first()


def read_full_text(db: Session, idea: Idea, viewer_id: str) -> str | None:
    """The ONLY way the full text leaves the module. None when the viewer may not read it."""
    if idea.owner_id == viewer_id:
        return crypto.open_secret(idea.full_text_enc)
    m = signed_match(db, idea.id, viewer_id)
    if m is None or m.owner_signed_at is None or m.builder_signed_at is None or _blocked(db, idea.owner_id, viewer_id):
        return None
    db.add(IdeaReveal(idea_id=idea.id, match_id=m.id, viewer_id=viewer_id))
    db.flush()
    events.publish(db, "ideamarket.idea_revealed", {"idea_id": idea.id, "match_id": m.id, "viewer_id": viewer_id})
    return crypto.open_secret(idea.full_text_enc)


# --- prior art and expert scores -------------------------------------------------------------------
def run_prior_art(db: Session, idea_id: str, owner_id: str) -> Idea:
    idea = get_idea(db, idea_id, owner_id)
    if idea.owner_id != owner_id:
        raise NotFound("idea not found")
    client = priorart.get_client()
    if client is None:  # default: other public teasers on Agora, compared locally
        others = db.execute(select(Idea).where(Idea.id != idea.id, Idea.status != "withdrawn").limit(500)).scalars()
        client = priorart.LocalPriorArtClient([{"title": o.title, "text": f"{o.title}. {o.teaser}",
                                                "source": f"agora:idea:{o.id}"} for o in others])
    # Only the public title + teaser are sent to the client; the sealed full text never leaves the module.
    result = priorart.assess(client.similar(f"{idea.title}. {idea.teaser}", limit=5))
    idea.prior_art = {**result, "basis": "title+teaser", "checked_at": utcnow().isoformat()}
    db.flush()
    return idea


def _expert_ok(db: Session, idea: Idea, expert_id: str) -> bool:
    try:
        from agora.modules.matching import api as matching
        mine = {f.lower() for f in matching.fields_of(db, expert_id)}
    except ImportError:
        return True  # matching not installed: any other human may score (logged assumption)
    return bool(mine & {f.lower() for f in idea.fields or []})


def add_score(db: Session, idea_id: str, expert_id: str, novelty: int, specificity: int, feasibility: int,
              note: str = "") -> Idea:
    idea = get_idea(db, idea_id, expert_id)
    if idea.owner_id == expert_id:
        raise Forbidden("you cannot score your own idea")
    if not _expert_ok(db, idea, expert_id):
        raise Forbidden("only people working in one of the idea's fields can score it")
    row = db.execute(select(IdeaScore).where(IdeaScore.idea_id == idea.id,
                                             IdeaScore.expert_id == expert_id)).scalars().first()
    if row is None:
        row = IdeaScore(idea_id=idea.id, expert_id=expert_id, novelty=novelty, specificity=specificity,
                        feasibility=feasibility)
        db.add(row)
    row.novelty, row.specificity, row.feasibility, row.note = novelty, specificity, feasibility, note[:1000]
    db.flush()
    return idea


def aggregate(db: Session, idea_id: str) -> dict:
    rows = list(db.execute(select(IdeaScore).where(IdeaScore.idea_id == idea_id)).scalars())
    out: dict[str, Any] = {"count": len(rows), "novelty": None, "specificity": None, "feasibility": None,
                           "overall": None}
    if rows:
        for k in ("novelty", "specificity", "feasibility"):
            out[k] = round(sum(getattr(r, k) for r in rows) / len(rows), 2)
        out["overall"] = round((out["novelty"] + out["specificity"] + out["feasibility"]) / 3, 2)
    return out


# --- matches ----------------------------------------------------------------------------------------
def _overlap(db: Session, idea: Idea, m: IdeaMatch, existing_work: str) -> None:
    """Forgetful Referee: does the builder's existing work already contain the idea? Answers only are kept."""
    ref = _referee()
    if ref is None or not existing_work.strip():
        m.overlap_check = "skipped"
        return
    try:
        with db.begin_nested():
            res = ref.run_check(db, {"kind": "user", "id": idea.owner_id}, {"kind": "user", "id": m.builder_id},
                                [OVERLAP_QUESTION], crypto.open_secret(idea.full_text_enc) or "", existing_work,
                                requested_by=m.builder_id, origin="ideamarket", origin_ref=m.id)
        m.overlap = {"answers": res.get("answers", {}), "session_id": res.get("session_id"),
                     "attested": res.get("attested")}
        m.overlap_check = "done"
    except Exception:  # noqa: BLE001 - optional check; never blocks a proposal
        log.warning("ideamarket overlap check failed for match %s", m.id)
        m.overlap_check = "failed"


def express_interest(db: Session, idea_id: str, builder_id: str, pitch: str, existing_work: str = "") -> IdeaMatch:
    idea = get_idea(db, idea_id, builder_id)  # 404 when blocked either way
    if idea.owner_id == builder_id:
        raise BadRequest("you cannot match with your own idea")
    if idea.status != "sealed":
        raise Conflict(f"idea is {idea.status}")
    if db.execute(select(IdeaMatch).where(IdeaMatch.idea_id == idea.id, IdeaMatch.builder_id == builder_id,
                                          IdeaMatch.status != "declined")).scalars().first():
        raise Conflict("you already have a match on this idea")
    text = terms.agreement_text(idea.title, idea.sha256, idea.seal_id, idea.terms)
    m = IdeaMatch(idea_id=idea.id, owner_id=idea.owner_id, builder_id=builder_id, pitch=pitch[:4000],
                  terms=dict(idea.terms), agreement_sha256=terms.agreement_hash(text))
    db.add(m)
    db.flush()  # existing_work is ignored here: the overlap check runs only after both sign (run_overlap)
    events.publish(db, "ideamarket.interest", {"match_id": m.id, "idea_id": idea.id, "builder_id": builder_id})
    notify(db, idea.owner_id, "ideamarket.interest", "A builder is interested in your idea", "",
           {"match_id": m.id, "idea_id": idea.id})
    return m


def run_overlap(db: Session, match_id: str, builder_id: str, existing_work: str) -> IdeaMatch:
    """Referee overlap check. Only after BOTH humans signed, so a builder cannot probe a sealed idea by guessing."""
    m = get_match(db, match_id, builder_id)
    if m.builder_id != builder_id:
        raise Forbidden("only the builder can submit existing work for the overlap check")
    if m.status != "signed":
        raise Conflict("the overlap check runs only after both sides have signed the Idea Agreement")
    if m.overlap_check == "done":
        raise Conflict("the overlap check has already run for this match")
    idea = db.get(Idea, m.idea_id)
    if idea is None:
        raise NotFound("match not found")
    _overlap(db, idea, m, existing_work)
    db.flush()
    return m


def get_match(db: Session, match_id: str, user_id: str) -> IdeaMatch:
    m = db.get(IdeaMatch, match_id)
    if m is None or user_id not in (m.owner_id, m.builder_id):
        raise NotFound("match not found")
    return m


def my_matches(db: Session, user_id: str) -> list[IdeaMatch]:
    return list(db.execute(select(IdeaMatch).where(or_(IdeaMatch.owner_id == user_id, IdeaMatch.builder_id == user_id))
                           .order_by(IdeaMatch.created_at.desc()).limit(200)).scalars())


def respond(db: Session, match_id: str, owner_id: str, accept: bool) -> IdeaMatch:
    m = get_match(db, match_id, owner_id)
    if m.owner_id != owner_id:
        raise Forbidden("only the idea's originator can do this")
    if m.status != "proposed" and not (m.status == "accepted" and not accept):
        raise Conflict(f"match is {m.status}")
    if accept and _blocked(db, m.owner_id, m.builder_id):
        raise NotFound("match not found")
    m.status = "accepted" if accept else "declined"
    db.flush()
    notify(db, m.builder_id, f"ideamarket.{m.status}", f"Your interest was {m.status}", "", {"match_id": m.id})
    return m


def sign(db: Session, match_id: str, user_id: str) -> IdeaMatch:
    """Caller must be a human (require_human on the route). Both signatures -> signed -> reveal allowed."""
    m = get_match(db, match_id, user_id)
    if m.status == "signed":
        return m
    if m.status != "accepted":
        raise Conflict("the originator must accept the match before the Idea Agreement can be signed")
    if _blocked(db, m.owner_id, m.builder_id):
        raise NotFound("match not found")
    if user_id == m.owner_id:
        m.owner_signed_at = m.owner_signed_at or utcnow()
    else:
        m.builder_signed_at = m.builder_signed_at or utcnow()
    if m.owner_signed_at and m.builder_signed_at:
        m.status = "signed"
        idea = db.get(Idea, m.idea_id)
        if idea is not None and idea.status == "sealed":
            idea.status = "matched"
        events.publish(db, "ideamarket.agreement_signed",
                       {"match_id": m.id, "idea_id": m.idea_id, "owner_id": m.owner_id, "builder_id": m.builder_id,
                        "agreement_sha256": m.agreement_sha256})
        for uid in (m.owner_id, m.builder_id):
            notify(db, uid, "ideamarket.signed", "Idea Agreement signed by both sides", "", {"match_id": m.id})
    db.flush()
    return m


def create_deal(db: Session, match_id: str, user_id: str, amount_minor: int, currency: str = "USD") -> IdeaMatch:
    """Open the Deal Card (escrow draft: builder pays, originator is paid). No money moves here."""
    m = get_match(db, match_id, user_id)
    if m.status != "signed":
        raise Conflict("both sides must sign the Idea Agreement before a Deal Card is created")
    if m.deal_id:
        return m
    escrow = _escrow()
    if escrow is None:
        return m  # deal_id stays null; the web app shows "payments unavailable"
    idea = db.get(Idea, m.idea_id)
    title = idea.title if idea is not None else "idea"
    text = terms.agreement_text(title, idea.sha256 if idea else "", idea.seal_id if idea else "", m.terms)
    deal = escrow.create_deal(
        db, m.builder_id, m.owner_id, f"Idea Market: {title}"[:200],
        [{"amount_minor": amount_minor, "description": "Payment to the idea's originator under the Idea Agreement",
          "condition": "both_sign_off"}],
        buyer_id=m.builder_id, description=f"Idea Agreement {m.agreement_sha256}", currency=currency,
        card={"deliverable": "Full idea text as sealed (already revealed under the signed Idea Agreement)",
              "licence": {"terms": text}})
    m.deal_id = str(deal["id"])
    db.flush()
    events.publish(db, "ideamarket.deal_created", {"match_id": m.id, "deal_id": m.deal_id})
    return m
