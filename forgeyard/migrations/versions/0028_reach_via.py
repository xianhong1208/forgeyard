"""How the gateway reaches a machine's replicas (1.7.0, issue #194).

- nodes.reach_via: "auto" for every existing machine (directly when the server can, else through the agent's
  reverse tunnel), "tunnel" (always through it) or "direct" (never). Only agents that declare the "tunnel" feature
  are reached through it; existing rows keep being dialled directly until their agent is updated.

Revision ID: 0028_reach_via
Revises: 0027_batches
Create Date: 2026-12-15 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = '0028_reach_via'
down_revision = '0027_batches'
branch_labels = None
depends_on = None

forgeyard_effect = "additive"
forgeyard_note = "adds nodes.reach_via"


def upgrade() -> None:
    # Plain ALTER TABLE … ADD COLUMN, never batch mode (a table rebuild; see 0011_budgets).
    op.add_column('nodes', sa.Column('reach_via', sa.String(length=16), nullable=False, server_default='auto'))


def downgrade() -> None:
    # Plain ALTER TABLE … DROP COLUMN (SQLite 3.35+), as in 0015_downloads.
    op.drop_column('nodes', 'reach_via')
