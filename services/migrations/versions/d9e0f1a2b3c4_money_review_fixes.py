"""money review fixes: payout `sent_at`, cumulative checkout refunds, legacy group-wallet escrow backfill

1. `escrow_payouts.sent_at`: set when a payout row goes `sending` (committed before the partner call).
2. `payments_checkouts.refunded_minor`: the cumulative amount refunded so far. Existing refunded checkouts get the
   amount of their (single, pre-fix) refund posting (`kind='refund'`, operation `checkout:<id>`).
3. Data: group-wallet deals funded before the deal escrow wallet existed get their unsettled total moved into it;
   ambiguous ones are quarantined for staff (agora/modules/escrow/legacyfund.py; review it first with
   `python -m agora.ops.escrow_legacy_backfill`, a dry run).

Downgrade drops the two columns. The backfill postings stay: they are balanced ledger rows (append-only ledger)
and the older code ignores the deal escrow wallet.

Revision ID: d9e0f1a2b3c4
Revises: c4d5e6f7a8b9
"""
import sqlalchemy as sa
from alembic import op

revision = "d9e0f1a2b3c4"
down_revision = "c4d5e6f7a8b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("escrow_payouts") as batch:
        batch.add_column(sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table("payments_checkouts") as batch:
        batch.add_column(sa.Column("refunded_minor", sa.BigInteger(), nullable=False, server_default="0"))
    op.execute(
        "UPDATE payments_checkouts SET refunded_minor = COALESCE((SELECT SUM(t.amount_minor) FROM payments_transactions t "
        "WHERE t.kind = 'refund' AND t.operation = 'checkout:' || payments_checkouts.id), 0) "
        "WHERE status IN ('paid', 'refunded')")
    from agora.modules.escrow.legacyfund import backfill

    report = backfill(op.get_bind(), apply=True)
    if report["backfilled"] or report["quarantined"]:
        print(f"escrow legacy backfill: {len(report['backfilled'])} backfilled, "
              f"{len(report['quarantined'])} quarantined for staff")


def downgrade() -> None:
    with op.batch_alter_table("payments_checkouts") as batch:
        batch.drop_column("refunded_minor")
    with op.batch_alter_table("escrow_payouts") as batch:
        batch.drop_column("sent_at")
