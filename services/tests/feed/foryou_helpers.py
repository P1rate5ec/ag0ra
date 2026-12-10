"""Helpers for the For you tests: posts with real timestamps on the stand-in feed engine, and a fixed clock."""
from datetime import UTC, datetime, timedelta

from agora.core.embeddings import embed_one
from agora.modules.feed import service
from agora.modules.feed.foryou import pipeline

NOW = datetime(2026, 12, 9, 12, tzinfo=UTC)


def post(social, author, text, visibility="public", minutes=30, index=None, db=None, **extra) -> str:
    """Post as `author` on the stand-in engine, `minutes` before NOW. `index=True` also writes Agora's index row."""
    sid = social.post_status(author.mastodon_account_id, text, visibility, extra.pop("in_reply_to", None))
    s = social.get_status(sid)
    s["created_at"] = (NOW - timedelta(minutes=minutes)).isoformat()
    s.update(extra)
    if index and db is not None:
        service.index_status(db, {"status_id": sid, "account_id": author.mastodon_account_id, "text": text,
                                  "visibility": visibility, "created_at": s["created_at"]})
        db.commit()
    return sid


def interest(monkeypatch, text: str | None) -> None:
    """The viewer's research fingerprint (the matching module's vector), or none."""
    monkeypatch.setattr("agora.modules.matching.api.fingerprint_vector",
                        lambda db, uid: embed_one(text) if text else None)


def run(db, user, limit=40, seen=None):
    return pipeline.run(db, user, limit, seen, now=NOW)


def ids(result) -> list[str]:
    return [i["id"] for i in result.items]
