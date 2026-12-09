"""payments: request fingerprints + owning operation on ledger transactions (audit C1); webhook inbox (audit C5)

Revision ID: c4e7a9b2d1f0
Revises: b0d5e1a7c3f2

Existing transactions keep operation NULL and fingerprint "" (replays of them are checked against fingerprints
recomputed from their own entries). Idempotency keys move from one global namespace to one per operation kind and
wallet: `scope` is backfilled as "<kind>:<wallet id>" (the paying wallet: the most negative wallet line, which is
the only wallet line for credit/charge/refund and the source for a transfer). Old keys were globally unique, so the
backfill cannot create duplicates. Downgrade restores the global unique index and fails if keys were reused across
scopes after the upgrade (resolve those by hand first).
"""
import sqlalchemy as sa
from alembic import op

revision = "c4e7a9b2d1f0"
down_revision = "b0d5e1a7c3f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("payments_transactions") as b:
        b.add_column(sa.Column("operation", sa.String(length=120), nullable=True))
        b.add_column(sa.Column("fingerprint", sa.String(length=64), nullable=False, server_default=""))
        b.add_column(sa.Column("scope", sa.String(length=96), nullable=False, server_default=""))
        b.create_unique_constraint("uq_payments_txn_operation", ["kind", "operation"])
    op.execute(
        "UPDATE payments_transactions SET scope = kind || ':' || COALESCE(("
        " SELECT e.wallet_id FROM payments_ledger_entries e WHERE e.transaction_id = payments_transactions.id"
        " AND e.wallet_id IS NOT NULL ORDER BY e.amount_minor, e.id LIMIT 1), '')"
    )
    op.drop_index("ix_payments_transactions_idempotency_key", table_name="payments_transactions")
    op.create_index("ix_payments_transactions_idempotency_key", "payments_transactions", ["idempotency_key"])
    with op.batch_alter_table("payments_transactions") as b:
        b.create_unique_constraint("uq_payments_txn_scope_key", ["scope", "idempotency_key"])
    op.create_table(
        "payments_webhook_inbox",
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("event_id", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("raw_type", sa.String(length=64), nullable=False),
        sa.Column("checkout_id", sa.String(length=64), nullable=False),
        sa.Column("provider_ref", sa.String(length=200), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=True),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("result", sa.String(length=32), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(length=200), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "event_id", name="uq_payments_webhook_event"),
    )
    for col in ("checkout_id", "provider_ref", "status", "received_at"):
        op.create_index(f"ix_payments_webhook_inbox_{col}", "payments_webhook_inbox", [col])


def downgrade() -> None:
    for col in ("checkout_id", "provider_ref", "status", "received_at"):
        op.drop_index(f"ix_payments_webhook_inbox_{col}", table_name="payments_webhook_inbox")
    op.drop_table("payments_webhook_inbox")
    with op.batch_alter_table("payments_transactions") as b:
        b.drop_constraint("uq_payments_txn_scope_key", type_="unique")
    op.drop_index("ix_payments_transactions_idempotency_key", table_name="payments_transactions")
    op.create_index("ix_payments_transactions_idempotency_key", "payments_transactions", ["idempotency_key"],
                    unique=True)
    with op.batch_alter_table("payments_transactions") as b:
        b.drop_column("scope")
        b.drop_constraint("uq_payments_txn_operation", type_="unique")
        b.drop_column("fingerprint")
        b.drop_column("operation")
