"""knotify: outbox claims (H8), notification ref uniqueness and keyset index (M3), webhook deliveries (M4)

Revision ID: c3a9e5f1b7d2
Revises: b0d5e1a7c3f2
"""
import sqlalchemy as sa
from alembic import op

revision = "c3a9e5f1b7d2"
down_revision = "b0d5e1a7c3f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("notifications_outbox", "notifications_email_outbox"):
        with op.batch_alter_table(table) as b:
            b.add_column(sa.Column("claimed_by", sa.String(length=64), nullable=True))
            b.add_column(sa.Column("claimed_until", sa.DateTime(timezone=True), nullable=True))
    # Keep the oldest item of any (user, ref) duplicates made before the constraint existed.
    op.execute("DELETE FROM notifications_items WHERE ref IS NOT NULL AND id NOT IN ("
               "SELECT keep_id FROM (SELECT MIN(id) AS keep_id FROM notifications_items WHERE ref IS NOT NULL "
               "GROUP BY user_id, ref) AS keep)")
    with op.batch_alter_table("notifications_items") as b:
        b.create_unique_constraint("uq_notifications_items_user_ref", ["user_id", "ref"])
    op.create_index("ix_notifications_items_user_created_id", "notifications_items", ["user_id", "created_at", "id"])
    op.create_table(
        "bridge_webhook_deliveries",
        sa.Column("key", sa.String(length=100), nullable=False),
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_bridge_webhook_deliveries_key", "bridge_webhook_deliveries", ["key"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_bridge_webhook_deliveries_key", table_name="bridge_webhook_deliveries")
    op.drop_table("bridge_webhook_deliveries")
    op.drop_index("ix_notifications_items_user_created_id", table_name="notifications_items")
    with op.batch_alter_table("notifications_items") as b:
        b.drop_constraint("uq_notifications_items_user_ref", type_="unique")
    for table in ("notifications_email_outbox", "notifications_outbox"):
        with op.batch_alter_table(table) as b:
            b.drop_column("claimed_until")
            b.drop_column("claimed_by")
