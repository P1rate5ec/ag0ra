from __future__ import annotations

import re
from typing import Any

import httpx
from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.ids import utcnow
from agora.core.models import User

from . import ids, limits, settings
from .clients_more import SOURCES, get_client
from .models import IntegrationConnection, IntegrationWork, SyncQuota

VERIFIED_SOURCES = ("orcid", "openalex")  # the only sources whose works can be verified (account = signed-in iD)
CLAIM_SOURCES = VERIFIED_SOURCES  # an unverified connection on these is an identity claim (one per member)
ONE_CLAIM = "you can claim one unverified identity at a time; remove it first"
WORK_COLS = ("source", "external_id", "doi", "title", "abstract", "year", "topics", "coauthor_keys", "cited_by_count", "url")


class IntegrationError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


def check_source(source: str) -> None:
    if source not in SOURCES:
        raise IntegrationError(404, f"unknown source {source}")


def get_connection(db: Session, user_id: str, source: str) -> IntegrationConnection | None:
    return db.execute(select(IntegrationConnection).where(
        IntegrationConnection.user_id == user_id, IntegrationConnection.source == source)).scalar_one_or_none()


def default_account(db: Session, user_id: str, source: str) -> str:
    user = db.get(User, user_id)
    if source in VERIFIED_SOURCES and user and user.orcid:
        return user.orcid
    return ""


def _invalid(source: str) -> IntegrationError:
    if source in VERIFIED_SOURCES:
        what = "ORCID iD (0000-0000-0000-0000)" + (" or OpenAlex author id (A123)" if source == "openalex" else "")
        return IntegrationError(422, f"enter a valid {what}")
    return IntegrationError(422, "invalid account_id")


def validate_account(db: Session, user_id: str, source: str, account_id: str | None) -> str:
    """The canonical account id for `source`, strictly validated (422 otherwise). ORCID iDs are checksum-checked and
    OpenAlex ids must be `A` + digits: either goes into an OpenAlex filter, where `|` and `,` change its meaning."""
    raw = (account_id or "").strip() or default_account(db, user_id, source)
    if len(raw) > 500 or any(c in raw for c in "\r\n\x00"):
        raise IntegrationError(422, "invalid account_id")
    if source == "google_scholar":
        if not re.match(r"^https://scholar\.google\.[a-z.]+/citations\?[^\s<>\"']*$", raw):
            raise IntegrationError(422, "give your public Google Scholar profile URL (https://scholar.google.com/citations?user=...)")
        return raw
    if source == "crossref":
        return ""  # no account: the member types DOIs at sync time
    if not raw:
        raise IntegrationError(422, "account_id is required for this source")
    if source == "orcid":
        account = ids.normalise_orcid(raw)
    elif source == "openalex":
        account = ids.normalise_orcid(raw) or ids.normalise_author(raw)
    else:
        account = raw if ids.valid_other_account(source, raw) else None
    if not account:
        raise _invalid(source)
    return account


def signed_in_orcid(db: Session, user_id: str) -> str | None:
    """The member's signed-in ORCID iD in canonical form (None without an ORCID sign-in)."""
    raw = verified_orcid(db, user_id)
    return (ids.normalise_orcid(raw) or raw.strip()) if raw else None


def _other_claim(db: Session, user_id: str, source: str, account: str) -> IntegrationConnection | None:
    """The member's other unverified identity claim (another source, or another identity on this source), if any:
    one at a time, and a different one must be removed first (the UI says so)."""
    return db.execute(select(IntegrationConnection).where(
        IntegrationConnection.user_id == user_id, IntegrationConnection.unverified.is_(True),
        IntegrationConnection.source.in_(CLAIM_SOURCES),
        or_(IntegrationConnection.source != source, IntegrationConnection.account_id != account))).scalars().first()


def connect(db: Session, user_id: str, source: str, consent: bool, account_id: str | None) -> IntegrationConnection:
    """Records explicit consent. Nothing is fetched until `sync`.

    The connection (and every work synced from it) is unverified unless the source is orcid/openalex AND the account
    is the member's signed-in ORCID iD. Verifying an iD removes other members' unverified claims of it."""
    check_source(source)
    if not consent:
        raise IntegrationError(400, "explicit consent is required before connecting a source")
    account = validate_account(db, user_id, source, account_id)
    signed = signed_in_orcid(db, user_id)
    verified = source in VERIFIED_SOURCES and bool(signed) and account == signed
    is_claim = not verified and source in CLAIM_SOURCES
    if is_claim and _other_claim(db, user_id, source, account) is not None:
        raise IntegrationError(409, ONE_CLAIM)
    conn = get_connection(db, user_id, source)
    changed = conn is not None and conn.account_id != account
    removed = 0
    try:
        with db.begin_nested():  # the partial unique index decides a race the check above lost (L3)
            if conn is None:
                conn = IntegrationConnection(user_id=user_id, source=source)
                db.add(conn)
            elif changed:
                # Another account on the same source: works from the old one must not stay mixed in (and be shown
                # as verified when the new account is the member's signed-in ORCID iD).
                removed = db.execute(delete(IntegrationWork).where(IntegrationWork.user_id == user_id,
                                                                   IntegrationWork.source == source)).rowcount or 0
            if conn.account_id != account:
                conn.display_name, conn.linked_orcid = "", None
            conn.account_id, conn.status, conn.consent_at, conn.last_error = account, "connected", utcnow(), ""
            if conn.id and bool(conn.unverified) != (not verified):
                db.execute(update(IntegrationWork).where(IntegrationWork.user_id == user_id,
                                                         IntegrationWork.source == source).values(unverified=not verified))
            conn.unverified = not verified
            if is_claim:
                conn.linked_orcid = ids.normalise_orcid(account) or conn.linked_orcid
            else:
                conn.linked_orcid = None
            db.flush()
    except IntegrityError as exc:
        raise IntegrationError(409, ONE_CLAIM) from exc
    if changed:
        events.publish(db, "integrations.removed", {"user_id": user_id, "source": source, "count": removed})
    if verified:
        supersede_claims(db, user_id, account)
    return conn


def sync(db: Session, user_id: str, source: str, secret: str = "", dois: list[str] | None = None) -> int:
    """Import works from the source. `secret` (Zotero key / GitHub token) is used for this call only, never stored."""
    check_source(source)
    conn = get_connection(db, user_id, source)
    if conn is None or conn.status not in ("connected", "error"):
        raise IntegrationError(409, "connect this source (and consent) before syncing")
    if source == "google_scholar":  # link only: no scraping, nothing to import
        conn.last_sync = utcnow()
        return 0
    try:
        limits.take_sync(db, user_id)
    except limits.RateLimited as exc:
        raise IntegrationError(429, str(exc)) from exc
    kw: dict[str, Any] = {}
    if secret and source == "zotero":
        kw["api_key"] = secret
    elif secret and source == "github":
        kw["token"] = secret
    try:
        client = get_client(source, **kw)
        assert client is not None
    except settings.IntegrationsConfigError as exc:
        raise IntegrationError(503, "research imports are not configured on this server") from exc
    try:
        items = client.fetch_works(conn.account_id, dois=dois or [])
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        conn.status, conn.last_error = "error", type(exc).__name__
        db.flush()
        raise IntegrationError(502, f"{source} did not respond usefully") from exc
    if source == "openalex" and conn.unverified and conn.linked_orcid is None and ids.is_canonical_author(conn.account_id):
        lookup = getattr(client, "author_orcid", None)  # the ORCID iD OpenAlex ties to a claimed author page
        conn.linked_orcid = lookup(conn.account_id) if lookup else None
    existing = {w.external_id: w for w in db.execute(select(IntegrationWork).where(
        IntegrationWork.user_id == user_id, IntegrationWork.source == source)).scalars()}
    count = 0
    for it in items:
        ext = str(it.get("external_id") or it.get("doi") or "")[:300]
        if not ext or not it.get("title"):
            continue
        row = existing.get(ext)
        if row is None:
            row = IntegrationWork(user_id=user_id, source=source, external_id=ext)
            db.add(row)
            existing[ext] = row
        for col in WORK_COLS[2:] + ("references",):
            if col in it:
                setattr(row, col, it[col])
        row.unverified = conn.unverified is not False
        count += 1
    conn.status, conn.last_error, conn.last_sync = "connected", "", utcnow()
    db.flush()
    events.publish(db, "integrations.synced", {"user_id": user_id, "source": source, "count": count})
    return count


def disconnect(db: Session, user_id: str, source: str) -> int:
    """Deletes the connection and every work imported from this source; matching hears `integrations.removed`."""
    check_source(source)
    had = get_connection(db, user_id, source) is not None
    res = db.execute(delete(IntegrationWork).where(IntegrationWork.user_id == user_id, IntegrationWork.source == source))
    db.execute(delete(IntegrationConnection).where(
        IntegrationConnection.user_id == user_id, IntegrationConnection.source == source))
    db.flush()
    count = res.rowcount or 0
    if had or count:
        events.publish(db, "integrations.removed", {"user_id": user_id, "source": source, "count": count})
    return count


def delete_all(db: Session, user_id: str) -> None:
    res = db.execute(delete(IntegrationWork).where(IntegrationWork.user_id == user_id))
    db.execute(delete(IntegrationConnection).where(IntegrationConnection.user_id == user_id))
    db.execute(delete(SyncQuota).where(SyncQuota.user_id == user_id))
    db.flush()
    events.publish(db, "integrations.removed", {"user_id": user_id, "source": "*", "count": res.rowcount or 0})


def _orcid_spellings(orcids: set[str]) -> list[str]:
    out: list[str] = []
    for o in orcids:
        out += [o, o.lower(), f"https://orcid.org/{o}", f"http://orcid.org/{o}", o.replace("-", "")]
    return out


def supersede_claims(db: Session, owner_id: str, orcid: str | None) -> int:
    """Verified ownership wins: the owner signed in with / verified `orcid`, so other members' unverified claims of
    it (the iD itself, or an OpenAlex page OpenAlex ties to it) are removed with their works. Silent: nobody is
    notified, and nothing about the owner is stored or published. Returns the number of claims removed."""
    canon = ids.normalise_orcid(orcid)
    if not canon:
        return 0
    rows = db.execute(select(IntegrationConnection.user_id, IntegrationConnection.source).where(
        IntegrationConnection.user_id != owner_id, IntegrationConnection.unverified.is_(True),
        IntegrationConnection.source.in_(CLAIM_SOURCES),
        or_(IntegrationConnection.account_id == canon, IntegrationConnection.linked_orcid == canon))).all()
    for uid, source in rows:
        disconnect(db, uid, source)
    return len(rows)


def superseded_sources(db: Session, user_id: str) -> set[str]:
    """Sources of this member's unverified claims whose identity another member verified (signed in with that ORCID
    iD). Their works stay on the claimant's own list (a 409 or a removal at claim time would tell the claimant who
    is a member) but `api.works_for` leaves them out, so they reach no other module."""
    claims = db.execute(select(IntegrationConnection).where(
        IntegrationConnection.user_id == user_id, IntegrationConnection.unverified.is_(True),
        IntegrationConnection.source.in_(CLAIM_SOURCES))).scalars().all()
    tied = {c.source: {o for o in (ids.normalise_orcid(c.account_id), c.linked_orcid) if o} for c in claims}
    wanted = set().union(*tied.values()) if tied else set()
    if not wanted:
        return set()
    owned = {ids.normalise_orcid(o) for o in db.execute(select(User.orcid).where(
        User.id != user_id, User.orcid.in_(_orcid_spellings(wanted)))).scalars()}
    return {source for source, orcids in tied.items() if orcids & owned}


def work_dict(w: IntegrationWork) -> dict[str, Any]:
    return {"id": w.id, "source": w.source, "external_id": w.external_id, "doi": w.doi, "title": w.title,
            "abstract": w.abstract, "year": w.year, "topics": w.topics or [], "coauthor_keys": w.coauthor_keys or [],
            "cited_by_count": w.cited_by_count, "url": w.url, "unverified": bool(w.unverified)}


def conn_dict(c: IntegrationConnection) -> dict[str, Any]:
    return {"source": c.source, "status": c.status, "account_id": c.account_id, "consent_at": c.consent_at,
            "last_sync": c.last_sync, "unverified": bool(c.unverified), "display_name": c.display_name or ""}


def list_works(db: Session, user_id: str, source: str | None = None) -> list[IntegrationWork]:
    q = select(IntegrationWork).where(IntegrationWork.user_id == user_id)
    if source:
        q = q.where(IntegrationWork.source == source)
    return list(db.execute(q.order_by(IntegrationWork.year.desc().nullslast(), IntegrationWork.title)).scalars())




def verified_orcid(db: Session, user_id: str) -> str | None:
    """The ORCID iD the member signed in with (set from the ORCID identity provider's claim at first sign-in), or
    None. An iD typed into a form is never 'verified': anyone can type anyone's iD."""
    user = db.get(User, user_id)
    return (user.orcid or None) if user else None


def is_verified(db: Session, c: IntegrationConnection) -> bool:
    orcid = signed_in_orcid(db, c.user_id)
    return bool(orcid) and c.unverified is False and c.source in VERIFIED_SOURCES and c.account_id.strip() == orcid


def import_verified(db: Session, user_id: str, sources: list[str]) -> dict[str, Any]:
    """Onboarding's optional works import: connect (the request itself is the consent) and sync ORCID / OpenAlex
    using ONLY the iD from the member's ORCID sign-in, so imported works are tied to an identity ORCID verified.
    409 without an ORCID sign-in (the member can still connect a source by hand from Profile, unverified)."""
    orcid = signed_in_orcid(db, user_id)
    if not orcid:
        raise IntegrationError(409, "sign in with ORCID to import verified works; you can add works by hand later")
    wanted = [s for s in VERIFIED_SOURCES if s in set(sources)]
    if not wanted:
        raise IntegrationError(422, "choose orcid and/or openalex")
    counts: dict[str, int] = {}
    errors: dict[str, str] = {}
    for source in wanted:
        connect(db, user_id, source, True, orcid)
        try:
            counts[source] = sync(db, user_id, source)
        except IntegrationError as exc:  # one source down must not lose the other's works
            errors[source] = exc.detail
    return {"orcid": orcid, "imported": counts, "errors": errors,
            "works": [work_dict(w) | {"verified": True} for w in list_works(db, user_id) if w.source in counts]}
