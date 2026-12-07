"""Agora fine-tuning labs: field labs where Agora's expert staff help a group fine-tune or adapt a model.
Data stays on the group's workspace by default; this module records descriptors, consent, cards, evals and
hand-over, and never trains anything itself."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.auth import Principal
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.groups import is_member, require_group_admin, require_member
from agora.core.ids import utcnow

from . import training
from .models import Card, DataSource, Engagement, EvalLink, Handover, Lab, LabStaff, TrainingJob

STAFF_ROLE = "ftlab_staff"
ACTIVE = ("scoped", "agreed", "training")
LOCATIONS = ("group_workspace", "agora_managed")
DESCRIPTOR_KEYS = {"name", "kind", "format", "size", "records", "location", "collected", "contains_personal_data",
                   "notes"}
LICENCES = ("own-work", "cc-by-4.0", "cc-by-nc-4.0", "cc0", "mit", "apache-2.0", "proprietary-licensed", "other")


def is_staff(db: Session, p: Principal, lab_id: str) -> bool:
    if STAFF_ROLE not in p.roles and not p.is_admin:
        return False
    return db.execute(select(LabStaff).where(LabStaff.lab_id == lab_id, LabStaff.user_id == p.user_id)).first() is not None


def create_lab(db: Session, p: Principal, name: str, field: str, capacity: int, description: str = "") -> Lab:
    if not p.is_admin:
        raise Forbidden("Agora admins only")
    lab = Lab(name=name, field=field.strip().lower(), capacity=max(1, capacity), description=description,
              created_by=p.user_id)
    db.add(lab)
    db.flush()
    return lab


def add_staff(db: Session, p: Principal, lab_id: str, user_id: str, title: str = "expert") -> LabStaff:
    if not p.is_admin:
        raise Forbidden("Agora admins only")
    if db.get(Lab, lab_id) is None:
        raise NotFound("lab not found")
    s = LabStaff(lab_id=lab_id, user_id=user_id, title=title)
    db.add(s)
    db.flush()
    return s


def get_engagement(db: Session, p: Principal, eid: str) -> Engagement:
    e = db.get(Engagement, eid)
    if e is None or not (is_member(db, e.group_id, p.user_id) or is_staff(db, p, e.lab_id)):
        raise NotFound("engagement not found")
    return e


def _require_staff(db: Session, p: Principal, e: Engagement) -> None:
    if not is_staff(db, p, e.lab_id):
        raise Forbidden("lab staff only")


def request(db: Session, p: Principal, lab_id: str, group_id: str, goal: str, base_model: str,
            training_location: str = "group_workspace") -> Engagement:
    require_member(db, group_id, p.user_id)
    if db.get(Lab, lab_id) is None:
        raise NotFound("lab not found")
    if training_location not in LOCATIONS:
        raise BadRequest(f"training_location must be one of {LOCATIONS}")
    e = Engagement(lab_id=lab_id, group_id=group_id, requested_by=p.user_id, goal=goal[:4000],
                   base_model=base_model[:200], training_location=training_location)
    db.add(e)
    db.flush()
    events.publish(db, "ftlabs.requested", {"engagement_id": e.id, "lab_id": lab_id, "group_id": group_id})
    return e


def scope(db: Session, p: Principal, e: Engagement, milestones: list[dict], acceptance_exam_id: str,
          acceptance_threshold: float, price_minor: int = 0, currency: str = "USD") -> Engagement:
    """Staff accept the request and propose terms. Capacity is enforced per lab."""
    _require_staff(db, p, e)
    if e.status not in ("requested", "scoped"):
        raise Conflict("engagement already agreed")
    lab = db.get(Lab, e.lab_id)
    active = db.execute(select(func.count()).select_from(Engagement).where(
        Engagement.lab_id == e.lab_id, Engagement.status.in_(ACTIVE), Engagement.id != e.id)).scalar_one()
    if lab and active >= lab.capacity:
        raise Conflict("lab is at capacity")
    if not 0 < acceptance_threshold <= 1:
        raise BadRequest("acceptance_threshold must be in (0, 1]: a House Exam mean score")
    e.milestones = [{"title": str(m.get("title", ""))[:200], "due": m.get("due"), "done": False} for m in milestones]
    e.acceptance_exam_id, e.acceptance_threshold = acceptance_exam_id, acceptance_threshold
    e.price_minor, e.currency = max(0, price_minor), currency
    e.staff_ids = sorted(set(e.staff_ids) | {p.user_id})
    e.status = "scoped"
    return e


def agree(db: Session, p: Principal, e: Engagement) -> Engagement:
    """A human group admin agrees to scope, threshold and price. Optional sandbox escrow deal."""
    require_group_admin(db, e.group_id, p.user_id)
    if e.status != "scoped":
        raise Conflict("nothing to agree yet")
    e.status, e.agreed_by = "agreed", p.user_id
    if e.price_minor > 0 and e.staff_ids:
        try:
            from agora.modules.escrow import api as escrow_api

            deal = escrow_api.create_deal(
                db, created_by=p.user_id, seller_id=e.staff_ids[0], buyer_group_id=e.group_id,
                title=f"Fine-tuning lab engagement {e.id[:8]}", purpose="hire", currency=e.currency,
                milestones=[{"amount_minor": e.price_minor, "description": "House Exam acceptance threshold met",
                             "condition": "score_threshold", "params": {"threshold": e.acceptance_threshold}}])
            e.deal_id = deal["id"]
        except Exception:  # noqa: BLE001 - payment optional; engagement continues unpaid
            e.deal_id = None
    events.publish(db, "ftlabs.agreed", {"engagement_id": e.id, "group_id": e.group_id})
    return e


def add_source(db: Session, p: Principal, e: Engagement, descriptor: dict, licence: str, consent_basis: str,
               sha256: str | None = None) -> DataSource:
    require_member(db, e.group_id, p.user_id)
    bad = set(descriptor) - DESCRIPTOR_KEYS
    if bad:
        raise BadRequest(f"descriptors only; unknown keys {sorted(bad)} (never upload the data itself)")
    if licence not in LICENCES:
        raise BadRequest(f"licence must be one of {LICENCES}")
    if not consent_basis.strip():
        raise BadRequest("a consent / rights basis is required for every data source")
    src = DataSource(engagement_id=e.id, descriptor={k: str(v)[:500] for k, v in descriptor.items()}, licence=licence,
                     consent={"by": p.user_id, "basis": consent_basis[:500], "at": utcnow().isoformat()},
                     sha256=(sha256 or None), added_by=p.user_id)
    db.add(src)
    db.flush()
    return src


def add_card(db: Session, p: Principal, e: Engagement, kind: str, content: dict) -> Card:
    if kind not in ("dataset", "model"):
        raise BadRequest("kind must be dataset or model")
    if not (is_staff(db, p, e.lab_id) or is_member(db, e.group_id, p.user_id)):
        raise Forbidden("not part of this engagement")
    prev = db.execute(select(func.max(Card.version)).where(Card.engagement_id == e.id, Card.kind == kind)).scalar()
    c = Card(engagement_id=e.id, kind=kind, version=(prev or 0) + 1, content=content, author_id=p.user_id)
    db.add(c)
    db.flush()
    return c


def submit_job(db: Session, p: Principal, e: Engagement, spec: dict) -> TrainingJob:
    _require_staff(db, p, e)
    if e.status not in ("agreed", "training"):
        raise Conflict("the group must agree to the engagement first")
    if not db.execute(select(DataSource).where(DataSource.engagement_id == e.id)).first():
        raise Conflict("register at least one data source with consent first")
    try:
        clean = training.validate_spec(spec)
    except (ValueError, TypeError) as exc:
        raise BadRequest(str(exc)) from exc
    backend = training.get_backend()
    ref = backend.submit(e.training_location, clean)
    res = backend.result(ref)
    job = TrainingJob(engagement_id=e.id, spec=clean, estimate=training.estimate(clean), backend_ref=ref,
                      submitted_by=p.user_id, status=backend.status(ref),
                      result={k: res[k] for k in ("metrics", "artifacts", "weights_sha256", "error") if k in res})
    db.add(job)
    e.status = "training"
    db.flush()
    return job


def record_eval(db: Session, p: Principal, e: Engagement, run_id: str) -> EvalLink:
    if not (is_staff(db, p, e.lab_id) or is_member(db, e.group_id, p.user_id)):
        raise Forbidden("not part of this engagement")
    from agora.modules.houseexam import api as he

    run = he.get_run(db, run_id)
    if run is None or run["group_id"] != e.group_id:
        raise NotFound("House Exam run not found for this group")
    if e.acceptance_exam_id and run["exam_id"] != e.acceptance_exam_id:
        raise BadRequest("run is not on the agreed acceptance exam")
    passed = run["score"] >= e.acceptance_threshold
    link = EvalLink(engagement_id=e.id, run_id=run_id, score=run["score"], passed=passed)
    db.add(link)
    if e.status == "training":
        e.status = "accepted" if passed else e.status
    if passed and e.deal_id:
        try:
            from agora.modules.escrow import api as escrow_api

            ms = escrow_api.deal_status(db, e.deal_id)["milestones"][0]
            escrow_api.record_score(db, e.deal_id, ms["id"], run["score"], f"houseexam:{run_id}")
        except Exception:  # noqa: BLE001, S110 - escrow settles on its own rules; record kept here regardless
            pass
    db.flush()
    events.publish(db, "ftlabs.evaluated", {"engagement_id": e.id, "run_id": run_id, "passed": passed})
    return link


def handover(db: Session, p: Principal, e: Engagement, weights_sha256: str, note: str = "") -> Handover:
    """Group admin records receipt. Ownership follows the group's rulebook (via ipregistry Clean Title if present)."""
    require_group_admin(db, e.group_id, p.user_id)
    if e.status != "accepted":
        raise Conflict("hand-over requires an accepted engagement (House Exam threshold met)")
    owners: list = [{"group_id": e.group_id, "share_bps": 10000}]
    title_id = None
    ip = None
    try:
        from agora.modules.ipregistry import api as ip

        t = ip.create_title(db, p.user_id, "model", f"Fine-tuned {e.base_model}", weights_sha256, owners=None,
                            group_id=e.group_id, meta={"ftlabs_engagement_id": e.id})
        title_id, owners = t.get("id"), t.get("owners", owners)
    except Exception:  # noqa: BLE001 - IP system optional; hand-over still recorded here
        ip, title_id = None, None
    if ip is not None and title_id:
        for src in db.execute(select(DataSource).where(DataSource.engagement_id == e.id)).scalars():
            try:
                ip.add_derived_from(db, title_id, p.user_id, licence=src.licence, consent_ref=f"ftlabs-source:{src.id}",
                                    external={"name": src.descriptor.get("name") or f"source {src.id[:8]}",
                                              "kind": "dataset"})
            except Exception:  # noqa: BLE001 - licence key not in the IP catalogue: record the edge without it
                try:
                    ip.add_derived_from(db, title_id, p.user_id, consent_ref=f"ftlabs-source:{src.id}",
                                        external={"name": src.descriptor.get("name") or f"source {src.id[:8]}",
                                                  "kind": "dataset"})
                except Exception:  # noqa: BLE001, S110
                    pass
    h = Handover(engagement_id=e.id, weights_sha256=weights_sha256, owners=owners, ip_title_id=title_id,
                 recorded_by=p.user_id, note=note[:2000])
    db.add(h)
    e.status = "handed_over"
    db.flush()
    events.publish(db, "ftlabs.handed_over", {"engagement_id": e.id, "group_id": e.group_id})
    return h


def engagement_dict(db: Session, e: Engagement) -> dict:
    q = lambda m: list(db.execute(select(m).where(m.engagement_id == e.id)).scalars())
    return {
        "id": e.id, "lab_id": e.lab_id, "group_id": e.group_id, "goal": e.goal, "base_model": e.base_model,
        "training_location": e.training_location, "staff_ids": e.staff_ids, "milestones": e.milestones,
        "acceptance": {"exam_id": e.acceptance_exam_id, "threshold": e.acceptance_threshold},
        "price_minor": e.price_minor, "currency": e.currency, "deal_id": e.deal_id, "status": e.status,
        "sources": [{"id": s.id, "descriptor": s.descriptor, "licence": s.licence, "consent": s.consent} for s in q(DataSource)],
        "cards": [{"id": c.id, "kind": c.kind, "version": c.version, "content": c.content} for c in q(Card)],
        "jobs": [{"id": j.id, "spec": j.spec, "estimate": j.estimate, "status": j.status, "result": j.result} for j in q(TrainingJob)],
        "evals": [{"run_id": v.run_id, "score": v.score, "passed": v.passed} for v in q(EvalLink)],
        "handover": [{"weights_sha256": h.weights_sha256, "owners": h.owners, "ip_title_id": h.ip_title_id}
                     for h in q(Handover)],
    }
