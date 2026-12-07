from sqlalchemy.orm import Mapped, mapped_column

from agora.core import events
from agora.core.db import Base, EmbeddingType, IdMixin, nearest
from agora.core.embeddings import embed_one
from agora.core.models import EventLog
from tests.conftest import auth


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_dev_auth_and_ban(client, make_user, db):
    from fastapi import Depends

    from agora.core.auth import Principal, get_principal

    @client.app.get("/whoami")
    def whoami(p: Principal = Depends(get_principal)):
        return {"id": p.user_id, "admin": p.is_admin}

    u = make_user()
    assert client.get("/whoami").status_code == 401
    assert client.get("/whoami", headers=auth(u)).json() == {"id": u.id, "admin": False}
    assert client.get("/whoami", headers=auth(u, "admin")).json()["admin"] is True
    u.status = "banned"
    db.commit()
    assert client.get("/whoami", headers=auth(u)).status_code == 403


def test_events_logged_and_isolated(db):
    seen = []

    @events.subscribe("t.ok")
    def ok(db_, payload):
        seen.append(payload)

    @events.subscribe("t.ok")
    def boom(db_, payload):
        raise RuntimeError("x")

    events.publish(db, "t.ok", {"a": 1})
    db.commit()
    assert seen == [{"type": "t.ok", "a": 1}]
    assert db.query(EventLog).filter_by(type="t.ok").count() == 1


def test_embeddings_and_nearest(db):
    class Doc(Base, IdMixin):
        __tablename__ = "t_docs"
        text: Mapped[str] = mapped_column()
        vec: Mapped[list | None] = mapped_column(EmbeddingType(256))

    Base.metadata.create_all(db.get_bind())
    texts = ["bayesian statistics for single-cell RNA sequencing", "medieval french poetry", "single-cell sequencing methods"]
    for t in texts:
        db.add(Doc(text=t, vec=embed_one(t)))
    db.commit()
    top = nearest(db, Doc, Doc.vec, embed_one("single-cell RNA statistics"), k=2)
    assert {d.text for d, _ in top} == {texts[0], texts[2]}
    assert top[0][1] >= top[1][1] > 0
