"""publishing figures table (perceptual hashes for duplicate figure screening)

Revision ID: a41f7c3e9b10
Revises: 515a95ae5a98
Create Date: 2026-12-06 00:30:00
"""
from alembic import op
import sqlalchemy as sa


revision = 'a41f7c3e9b10'
down_revision = '515a95ae5a98'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('publishing_figures',
    sa.Column('manuscript_id', sa.String(length=64), nullable=False),
    sa.Column('filename', sa.String(length=200), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('phash', sa.String(length=16), nullable=False),
    sa.Column('width', sa.Integer(), nullable=False),
    sa.Column('height', sa.Integer(), nullable=False),
    sa.Column('uploaded_by', sa.String(length=64), nullable=False),
    sa.Column('id', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_publishing_figures_manuscript_id'), 'publishing_figures', ['manuscript_id'], unique=False)
    op.create_index(op.f('ix_publishing_figures_phash'), 'publishing_figures', ['phash'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_publishing_figures_phash'), table_name='publishing_figures')
    op.drop_index(op.f('ix_publishing_figures_manuscript_id'), table_name='publishing_figures')
    op.drop_table('publishing_figures')
