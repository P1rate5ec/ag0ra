import threading
from datetime import timedelta

from sqlalchemy.orm import sessionmaker

from agora.core import db as core_db
from agora.core import groups
from agora.core.ids import utcnow
from agora.core.models import EventLog
from agora.modules.payments import api, service


def _events(db, t):
    return db.query(EventLog).filter(EventLog.type == t).all()


def test_low_balance_and_grace(db, make_user):
    a, b = make_user(), make_user()
    g = groups.create_group(db, "G", a.id, [b.id])
    w = api.get_or_create_wallet(db, "group", g.id)["wallet_id"]
    api.credit_wallet(db, w, 2000, "top", "t1")
    api.set_low_balance(db, w, threshold_minor=1500, grace_days=7)
    assert service.check_wallet(db, w) == "ok"
    assert api.charge_wallet(db, w, 1000, "vps", "bill1") is True  # balance 1000 < 1500
    low = _events(db, "payments.wallet_low")
    assert len(low) == 1 and low[0].payload == {"wallet_id": w, "owner_kind": "group", "owner_id": g.id}
    notes = [e for e in _events(db, "notify") if e.payload["kind"] == "payments.wallet_low"]
    assert {n.payload["user_id"] for n in notes} == {a.id, b.id}
    t0 = utcnow()
    assert service.check_wallet(db, w, t0 + timedelta(days=3)) == "low"
    assert len(_events(db, "payments.wallet_low")) == 1  # once per episode
    assert service.check_wallet(db, w, t0 + timedelta(days=8)) == "grace_expired"
    assert service.check_wallet(db, w, t0 + timedelta(days=9)) == "grace_expired"
    assert len(_events(db, "payments.wallet_grace_expired")) == 1
    api.credit_wallet(db, w, 600, "top", "t2")  # recovers
    assert service.check_wallet(db, w) == "ok"
    assert api.charge_wallet(db, w, 200, "vps", "bill2")
    assert len(_events(db, "payments.wallet_low")) == 2  # new episode


def test_run_daily(db, make_user):
    from agora.modules.payments import splits

    a, b = make_user(), make_user()
    g = groups.create_group(db, "G", a.id, [b.id])
    splits.create_plan(db, g.id, a.id, "equal", 1001)
    out = service.run_daily(db)
    assert out["contributions_opened"] == 2 and out["reminders_sent"] == 2
    service.run_daily(db)
    service.run_daily(db)
    assert service.run_daily(db)["reminders_sent"] == 0  # capped at 3 reminders


def test_concurrent_charges_never_overdraw(tmp_path):
    engine = core_db.make_engine(f"sqlite+pysqlite:///{tmp_path}/c.db")
    core_db.Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as s:
        w = api.get_or_create_wallet(s, "group", "g1")["wallet_id"]
        api.credit_wallet(s, w, 1000, "top", "seed")
        s.commit()
    results: list[bool] = []
    errors: list[Exception] = []
    barrier = threading.Barrier(10)

    def worker(i: int) -> None:
        with Session() as s:
            barrier.wait()
            try:
                ok = api.charge_wallet(s, w, 300, "bill", f"charge-{i}")
                s.commit()
                results.append(ok)
            except Exception as exc:  # noqa: BLE001
                s.rollback()
                errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    assert results.count(True) == 3
    with Session() as s:
        assert api.wallet_balance(s, w) == 100
    engine.dispose()
