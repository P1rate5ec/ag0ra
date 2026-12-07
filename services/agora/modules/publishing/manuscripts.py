"""Manuscripts: write, versions, authors and CRediT, author confirmation, preprint deposit."""
from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest, Conflict, Forbidden
from agora.core.ids import utcnow
from agora.core.models import User

from . import clients
from .common import (
    STATEMENT,
    authors_of,
    get_manuscript,
    require_author,
    require_group_member,
    seal,
    sha256_text,
)
from .models import PubAuthor, PubDeposit, PubManuscript, PubVersion

FORMATS = ("markdown", "latex")
TARGETS = ("zenodo", "arxiv", "biorxiv", "medrxiv")
# Persisted event fields (core.events minimizes everything else). makingof reads preprint milestones from event_log,
# so they are kept beyond the default retention; a DOI is public once a preprint is posted.
events.register_persisted_fields("publishing.preprint_posted", ("manuscript_id", "doi", "group_id"), retain_days=None)
events.register_persisted_fields("publishing.review_submitted", ("manuscript_id", "review_id", "doi", "group_id"))
events.register_persisted_fields("publishing.journal_decision", ("submission_id", "journal_id", "decision"))
events.register_persisted_fields("publishing.article_published", ("submission_id", "doi", "journal_id"))
LICENSES = {"CC-BY-4.0": "cc-by-4.0", "CC0-1.0": "cc-zero", "CC-BY-SA-4.0": "cc-by-sa-4.0", "CC-BY-NC-4.0": "cc-by-nc-4.0"}


def create(db: Session, user_id: str, group_id: str, title: str, abstract: str = "", fmt: str = "markdown",
           keywords: list[str] | None = None, license: str = "CC-BY-4.0", funding: list[str] | None = None,
           references: list[str] | None = None, content: str = "", ledger_subject_id: str | None = None) -> PubManuscript:
    groups.require_member(db, group_id, user_id)
    if fmt not in FORMATS:
        raise BadRequest("format must be markdown or latex")
    if license not in LICENSES:
        raise BadRequest(f"license must be one of {', '.join(LICENSES)}")
    if not title.strip():
        raise BadRequest("title required")
    ms = PubManuscript(group_id=group_id, created_by=user_id, title=title.strip()[:500], abstract=abstract, fmt=fmt,
                       keywords=[k[:80] for k in (keywords or [])][:20], license=license,
                       funding=[f[:300] for f in (funding or [])][:20],
                       references=[r[:1000] for r in (references or [])][:500], ledger_subject_id=ledger_subject_id)
    db.add(ms)
    db.flush()
    if content:
        add_version(db, ms.id, user_id, content, "initial draft")
    return ms


def update_meta(db: Session, ms: PubManuscript, user_id: str, **fields: Any) -> PubManuscript:
    require_group_member(db, ms, user_id)
    if ms.status not in ("draft", "ready"):
        raise Conflict("metadata is frozen once a preprint is posted; add a new version instead")
    for k in ("title", "abstract", "keywords", "funding", "references", "license", "fmt"):
        if fields.get(k) is not None:
            if k == "license" and fields[k] not in LICENSES:
                raise BadRequest("unknown license")
            if k == "fmt" and fields[k] not in FORMATS:
                raise BadRequest("bad format")
            setattr(ms, k, fields[k])
    db.flush()
    return ms


def add_version(db: Session, manuscript_id: str, user_id: str, content: str, note: str = "") -> PubVersion:
    ms = get_manuscript(db, manuscript_id)
    require_group_member(db, ms, user_id)
    if not content.strip():
        raise BadRequest("content required")
    if len(content) > 2_000_000:
        raise BadRequest("content too large")
    n = (db.execute(select(func.max(PubVersion.number)).where(PubVersion.manuscript_id == ms.id)).scalar() or 0) + 1
    v = PubVersion(manuscript_id=ms.id, number=n, content=content, sha256=sha256_text(content), created_by=user_id,
                   note=note[:500])
    db.add(v)
    db.flush()
    return v


def versions(db: Session, manuscript_id: str) -> list[PubVersion]:
    return list(db.execute(select(PubVersion).where(PubVersion.manuscript_id == manuscript_id)
                           .order_by(PubVersion.number)).scalars())


def latest_version(db: Session, manuscript_id: str) -> PubVersion | None:
    vs = versions(db, manuscript_id)
    return vs[-1] if vs else None


# ---- authors ----

def sync_authors(db: Session, ms: PubManuscript, user_id: str, manual: list[dict[str, Any]] | None = None) -> list[PubAuthor]:
    """Author list and CRediT roles from the contribution ledger (`ledger.api.credit_statement`); falls back to
    `manual` ([{user_id, roles}]) when the ledger is unavailable or has no entries. Confirmations are kept."""
    require_group_member(db, ms, user_id)
    if ms.status not in ("draft", "ready"):
        raise Conflict("author list is frozen once a preprint is posted")
    rows: list[dict[str, Any]] = []
    source = "manual"
    try:
        from agora.modules.ledger import api as ledger_api

        st = ledger_api.credit_statement(db, ms.group_id, ms.ledger_subject_id or ms.id)
        rows = [{"user_id": a["user_id"], "name": a.get("name"), "roles": a.get("roles", [])} for a in st.get("authors", [])]
        source = "ledger"
    except (ImportError, Exception):  # noqa: BLE001 - ledger down or empty: fall back to the manual list
        rows = []
    if not rows:
        rows = list(manual or [])
        source = "manual"
    if not rows:
        raise BadRequest("no ledger entries for this manuscript; supply a manual author list")
    existing = {a.user_id: a for a in authors_of(db, ms.id)}
    keep: set[str] = set()
    for pos, r in enumerate(rows):
        uid = r["user_id"]
        u = db.get(User, uid)
        if u is None or u.is_agent:
            raise BadRequest("authors must be human users")
        if not groups.is_member(db, ms.group_id, uid):
            raise BadRequest("authors must be members of the group")
        keep.add(uid)
        a = existing.get(uid)
        if a is None:
            a = PubAuthor(manuscript_id=ms.id, user_id=uid, name="")
            db.add(a)
        a.name = (r.get("name") or u.display_name or "Unknown")[:200]
        a.roles = list(r.get("roles") or [])
        a.position = pos
        a.source = source
    for uid, a in existing.items():
        if uid not in keep:
            db.delete(a)
    db.flush()
    return authors_of(db, ms.id)


def confirm_authorship(db: Session, ms: PubManuscript, user_id: str, orcid_consent: bool = False) -> PubAuthor:
    a = require_author(db, ms, user_id)
    a.confirmed_at = a.confirmed_at or utcnow()
    a.orcid_consent = orcid_consent
    db.flush()
    return a


def mark_ready(db: Session, ms: PubManuscript, user_id: str) -> PubManuscript:
    require_group_member(db, ms, user_id)
    if ms.status != "draft":
        raise Conflict(f"manuscript is {ms.status}")
    if not ms.abstract.strip() or latest_version(db, ms.id) is None:
        raise BadRequest("an abstract and at least one version are required")
    if not authors_of(db, ms.id):
        raise BadRequest("set the author list first")
    ms.status = "ready"
    db.flush()
    return ms


# ---- deposit ----

def _creators(db: Session, ms: PubManuscript) -> list[dict[str, str]]:
    out = []
    for a in authors_of(db, ms.id):
        u = db.get(User, a.user_id)
        c = {"name": a.name}
        if u and u.orcid:
            c["orcid"] = u.orcid
        out.append(c)
    return out


def deposit_metadata(db: Session, ms: PubManuscript, v: PubVersion) -> dict[str, Any]:
    md: dict[str, Any] = {
        "upload_type": "publication", "publication_type": "preprint", "title": ms.title,
        "description": ms.abstract or ms.title, "creators": _creators(db, ms), "keywords": ms.keywords,
        "license": LICENSES[ms.license], "access_right": "open", "version": str(v.number),
    }
    if ms.funding:
        md["notes"] = "Funding: " + "; ".join(ms.funding)
    return md


def package_for(db: Session, ms: PubManuscript, v: PubVersion, target: str) -> dict[str, Any]:
    names = {"arxiv": "arXiv", "biorxiv": "bioRxiv", "medrxiv": "medRxiv"}
    return {
        "target": target,
        "files": {f"manuscript.{'md' if ms.fmt == 'markdown' else 'tex'}": v.sha256, "metadata.json": "see metadata"},
        "metadata": deposit_metadata(db, ms, v),
        "checklist": [
            f"Create or sign in to your own {names[target]} account (the author submits; Agora does not submit for you).",
            "Upload manuscript and metadata from this package.",
            "Check licence, categories and endorsement requirements on the server's current instructions.",
            "bioRxiv/medRxiv: confirm ethics and clinical-trial declarations." if target != "arxiv"
            else "arXiv: first-time submitters may need an endorsement; LaTeX sources must compile there.",
            "Paste the identifier you receive back into Agora to mark the preprint as posted.",
        ],
        "statement": f"{names[target]} has no open deposit API for third parties as far as we know (unverified): "
                     "this is a prepared package, not a submission.",
    }


def post_preprint(db: Session, ms: PubManuscript, user_id: str, target: str = "zenodo", version_id: str | None = None,
                  post_to_feed: bool = True) -> dict[str, Any]:
    require_group_member(db, ms, user_id)
    if target not in TARGETS:
        raise BadRequest(f"target must be one of {', '.join(TARGETS)}")
    if ms.status == "draft":
        raise Conflict("mark the manuscript ready first")
    if ms.status == "accepted":
        raise Conflict("already accepted")
    authors = authors_of(db, ms.id)
    missing = [a.name for a in authors if a.confirmed_at is None]
    if not authors or missing:
        raise Forbidden("every listed author must confirm authorship before any deposit"
                        + (f" (waiting: {', '.join(missing)})" if missing else ""))
    v = db.get(PubVersion, version_id) if version_id else latest_version(db, ms.id)
    if v is None or v.manuscript_id != ms.id:
        raise BadRequest("version not found")
    v.seal_id = v.seal_id or seal(db, user_id, v.sha256, "manuscript_version",
                                  {"manuscript_id": ms.id, "version": v.number, "title": ms.title})
    dep = PubDeposit(manuscript_id=ms.id, version_id=v.id, target=target, status="package_prepared", by_user=user_id)
    if target == "zenodo":
        z = clients.get_zenodo()
        d = z.create_deposition()
        z.upload(d, f"manuscript.{'md' if ms.fmt == 'markdown' else 'tex'}", v.content.encode("utf-8"))
        z.set_metadata(d, deposit_metadata(db, ms, v))
        res = z.publish(d)
        dep.status, dep.doi, dep.record_id = "published", res["doi"], str(res["id"])
        db.add(dep)
        db.flush()
        _after_posted(db, ms, v, dep, user_id, post_to_feed)
    else:
        dep.package = package_for(db, ms, v, target)
        db.add(dep)
        db.flush()
    return deposit_view(dep)


def confirm_external_submission(db: Session, ms: PubManuscript, deposit_id: str, user_id: str, identifier: str,
                                post_to_feed: bool = True) -> dict[str, Any]:
    """The author reports the identifier (arXiv id, bioRxiv DOI) they received after submitting themselves."""
    require_group_member(db, ms, user_id)
    dep = db.get(PubDeposit, deposit_id)
    if dep is None or dep.manuscript_id != ms.id or dep.status != "package_prepared":
        raise BadRequest("no pending package with that id")
    if not identifier.strip():
        raise BadRequest("identifier required")
    dep.doi, dep.status = identifier.strip()[:128], "published"
    v = db.get(PubVersion, dep.version_id)
    assert v is not None
    _after_posted(db, ms, v, dep, user_id, post_to_feed)
    return deposit_view(dep)


def _after_posted(db: Session, ms: PubManuscript, v: PubVersion, dep: PubDeposit, user_id: str, post_to_feed: bool) -> None:
    v.doi = dep.doi
    ms.doi = ms.doi or dep.doi
    if ms.status == "ready":
        ms.status = "preprint_posted"
    results = []
    for a in authors_of(db, ms.id):
        u = db.get(User, a.user_id)
        if not a.orcid_consent or not u or not u.orcid:
            results.append({"user_id": a.user_id, "pushed": False, "reason": "no consent or no ORCID iD"})
            continue
        try:
            put = clients.get_orcid().add_work(u.orcid, {"title": ms.title, "type": "preprint", "doi": dep.doi,
                                                        "url": f"https://doi.org/{dep.doi}"})
            results.append({"user_id": a.user_id, "pushed": True, "put_code": put})
        except Exception:  # noqa: BLE001
            results.append({"user_id": a.user_id, "pushed": False, "reason": "ORCID push failed"})
    dep.orcid_results = results
    if post_to_feed:
        poster = db.get(User, user_id)
        if poster and poster.mastodon_account_id:
            from agora.core.bridge import get_social_bridge

            get_social_bridge().post_status(poster.mastodon_account_id,
                                            f"New preprint on Agora: {ms.title} https://doi.org/{dep.doi}")
    events.publish(db, "publishing.preprint_posted", {"manuscript_id": ms.id, "doi": dep.doi, "group_id": ms.group_id})
    db.flush()


def deposit_view(d: PubDeposit) -> dict[str, Any]:
    return {"id": d.id, "manuscript_id": d.manuscript_id, "version_id": d.version_id, "target": d.target,
            "status": d.status, "doi": d.doi, "package": d.package, "orcid": d.orcid_results, "statement": STATEMENT}


def manuscript_view(db: Session, ms: PubManuscript, with_content: bool = False) -> dict[str, Any]:
    vs = versions(db, ms.id)
    out: dict[str, Any] = {
        "id": ms.id, "group_id": ms.group_id, "title": ms.title, "abstract": ms.abstract, "format": ms.fmt,
        "keywords": ms.keywords, "license": ms.license, "funding": ms.funding, "references": ms.references,
        "status": ms.status, "doi": ms.doi, "round": ms.round,
        "authors": [{"user_id": a.user_id, "name": a.name, "roles": a.roles, "confirmed": a.confirmed_at is not None}
                    for a in authors_of(db, ms.id)],
        "versions": [{"id": v.id, "number": v.number, "sha256": v.sha256, "seal_id": v.seal_id, "doi": v.doi,
                      "created_at": v.created_at.isoformat(), **({"content": v.content} if with_content else {})}
                     for v in vs],
        "statement": STATEMENT,
    }
    return out

