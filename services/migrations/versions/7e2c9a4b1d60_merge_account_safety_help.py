"""Merge the account security, safety, support, vault recovery and notification/lifecycle migrations.

Revision ID: 7e2c9a4b1d60
Revises: 1b78378d985c, 31726e50a1c8, a69814325ce6, d5beee5db8e8, fa0bf026ae49
"""
from __future__ import annotations

revision = "7e2c9a4b1d60"
down_revision = ("1b78378d985c", "31726e50a1c8", "a69814325ce6", "d5beee5db8e8", "fa0bf026ae49")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
