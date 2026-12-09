"""Migration d9e0f1a2b3c4 on data written by the OLD schema: legacy group-wallet deals are backfilled or quarantined,
refunded checkouts get their cumulative refunded amount. SQLite file by default; AGORA_TEST_MIGRATIONS_URL=<empty
Postgres database> runs it there."""
from __future__ import annotations

import json
import os
from datetime import UTC, datetime

import sqlalchemy as sa

from tests.core.test_migrations import _alembic

PREV = "c4d5e6f7a8b9"


def _fill(conn: sa.Connection, table: str, **values: object) -> None:
    """Insert a row giving every NOT NULL column without a server default a plain value of its type."""
    now = datetime.now(UTC)
    row: dict[str, object] = {}
    for c in sa.inspect(conn).get_columns(table):
        if c["name"] in values or c["nullable"] or c.get("default") is not None:
            continue
        t = c["type"]
        row[c["name"]] = (now if isinstance(t, sa.DateTime) else False if isinstance(t, sa.Boolean)
                          else 0 if isinstance(t, sa.Integer | sa.BigInteger | sa.Numeric)
                          else json.dumps({}) if isinstance(t, sa.JSON) else "x")
    row.update(values)
    cols = ", ".join(row)
    conn.execute(sa.text(f"INSERT INTO {table} ({cols}) VALUES ({', '.join(':' + k for k in row)})"),
                 {k: json.dumps(v) if isinstance(v, dict) else v for k, v in row.items()})


def _legacy_deal(conn: sa.Connection, did: str, group: str, gw: str, charge: int, total: int = 1000) -> None:
    _fill(conn, "escrow_deals", id=did, created_by="u1", buyer_id="u1", buyer_group_id=group, seller_id="u2",
          title="t", total_minor=total, fee_bps=0, state="in_progress", provider="group_wallet", currency="USD",
          meta={}, rail="card")
    _fill(conn, "escrow_milestones", id=f"{did}_m", deal_id=did, position=0, amount_minor=total, state="releasing",
          payout={"pending": True, "status": "requested"})
    _fill(conn, "escrow_payouts", id=f"{did}_p", deal_id=did, milestone_id=f"{did}_m", rail="group_wallet",
          op="release", key=f"release:{did}_m", attempt=1, amount_minor=total, fee_minor=0, currency="USD",
          destination="user:u2", ref_name="ref", status="requested")
    _fill(conn, "escrow_events", id=f"{did}_e", deal_id=did, action="funded", to_state="funded", data={})
    _fill(conn, "payments_transactions", id=f"{did}_t", idempotency_key=f"fund:{did}", scope=f"charge:{gw}",
          kind="charge", memo=f"escrow {did}: t", source="wallet", currency="USD", amount_minor=charge, fingerprint="")
    _fill(conn, "payments_ledger_entries", id=f"{did}_l1", transaction_id=f"{did}_t", account=f"wallet:{gw}",
          wallet_id=gw, amount_minor=-charge, currency="USD", memo="m")
    _fill(conn, "payments_ledger_entries", id=f"{did}_l2", transaction_id=f"{did}_t", account="spend:general",
          amount_minor=charge, currency="USD", memo="m")


def test_upgrade_backfills_legacy_money_data(tmp_path):
    url = os.environ.get("AGORA_TEST_MIGRATIONS_URL") or f"sqlite+pysqlite:///{tmp_path / 'm.db'}"
    up = _alembic(url, "upgrade", PREV)
    assert up.returncode == 0, up.stderr[-2000:]
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        _fill(conn, "payments_wallets", id="gw1", owner_kind="group", owner_id="g1", currency="USD", custodian="fake",
              version=0, low_threshold_minor=0, grace_days=7, grace_expired_notified=False)
        _fill(conn, "payments_wallets", id="gw2", owner_kind="group", owner_id="g2", currency="USD", custodian="fake",
              version=0, low_threshold_minor=0, grace_days=7, grace_expired_notified=False)
        _legacy_deal(conn, "dok", "g1", "gw1", 1000)
        _legacy_deal(conn, "dbad", "g2", "gw2", 900)  # the charge differs from the deal total: ambiguous
        _fill(conn, "payments_checkouts", id="co1", wallet_id="gw1", payer_user_id="u1", amount_minor=1000,
              currency="USD", method="card", provider="fake", status="refunded")
        _fill(conn, "payments_transactions", id="rt1", idempotency_key="refund:co1", scope="refund:gw1", kind="refund",
              memo="r", source="fake", currency="USD", amount_minor=400, operation="checkout:co1", fingerprint="")
    up = _alembic(url, "upgrade", "head")
    assert up.returncode == 0, up.stderr[-2000:]
    with engine.connect() as conn:
        def one(q: str, **kw: object) -> object:
            return conn.execute(sa.text(q), kw).scalar()

        dw = one("SELECT id FROM payments_wallets WHERE owner_kind='pool' AND owner_id='escrow_deal:dok'")
        assert one("SELECT SUM(amount_minor) FROM payments_ledger_entries WHERE account = :a", a=f"wallet:{dw}") == 1000
        assert one("SELECT SUM(amount_minor) FROM payments_ledger_entries") == 0
        assert one("SELECT COUNT(*) FROM payments_transactions WHERE operation='escrow_backfill:dbad'") == 0
        meta = one("SELECT meta FROM escrow_deals WHERE id='dbad'")
        assert json.loads(meta)["legacy_funding"]["status"] == "quarantined" if isinstance(meta, str) else \
            meta["legacy_funding"]["status"] == "quarantined"
        assert one("SELECT COUNT(*) FROM escrow_events WHERE action='legacy_funding_quarantined'") == 1
        assert one("SELECT refunded_minor FROM payments_checkouts WHERE id='co1'") == 400
    engine.dispose()
