"""escrow payouts table and single-use group funding votes (Kimi audit C2/C3/C4)

Revision ID: c7e3a91d4b20
Revises: b0d5e1a7c3f2
"""
import sqlalchemy as sa
from alembic import op

revision = "c7e3a91d4b20"
down_revision = "b0d5e1a7c3f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "escrow_payouts",
        sa.Column("deal_id", sa.String(length=64), nullable=False),
        sa.Column("milestone_id", sa.String(length=64), nullable=False),
        sa.Column("rail", sa.String(length=16), nullable=False),
        sa.Column("op", sa.String(length=16), nullable=False),
        sa.Column("key", sa.String(length=160), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("fee_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("destination", sa.String(length=128), nullable=False),
        sa.Column("ref_name", sa.String(length=16), nullable=False),
        sa.Column("provider_ref", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("provider_status", sa.String(length=32), nullable=True),
        sa.Column("last_event_id", sa.String(length=128), nullable=True),
        sa.Column("last_error", sa.String(length=200), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
    )
    op.create_index("ix_escrow_payouts_deal_id", "escrow_payouts", ["deal_id"])
    op.create_index("ix_escrow_payouts_milestone_id", "escrow_payouts", ["milestone_id"])
    op.create_index("ix_escrow_payouts_provider_ref", "escrow_payouts", ["provider_ref"])
    op.create_index("ix_escrow_payouts_status", "escrow_payouts", ["status"])
    # Existing rows: a group_vote_id shared by two deals would fail here; the lead must reconcile such deals by hand
    # (Kimi: never auto-resolve ambiguous funding). Older generic votes stay recorded but cannot fund new deals.
    with op.batch_alter_table("escrow_deals") as batch:
        batch.create_unique_constraint("uq_escrow_deal_group_vote", ["group_vote_id"])


def downgrade() -> None:
    with op.batch_alter_table("escrow_deals") as batch:
        batch.drop_constraint("uq_escrow_deal_group_vote", type_="unique")
    op.drop_index("ix_escrow_payouts_status", table_name="escrow_payouts")
    op.drop_index("ix_escrow_payouts_provider_ref", table_name="escrow_payouts")
    op.drop_index("ix_escrow_payouts_milestone_id", table_name="escrow_payouts")
    op.drop_index("ix_escrow_payouts_deal_id", table_name="escrow_payouts")
    op.drop_table("escrow_payouts")
