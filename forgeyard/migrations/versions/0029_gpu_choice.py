"""The cards a deployment may use on its machine (1.7.0, issue #433).

- deployments.gpu_keys: the accelerator keys ("<vendor>:<uuid>", as in the machine's GPU allowlist) a deployment
  pinned to one machine chose. Empty for every existing deployment: Automatic, placement as before.

Revision ID: 0029_gpu_choice
Revises: 0028_reach_via
Create Date: 2026-12-16 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = '0029_gpu_choice'
down_revision = '0028_reach_via'
branch_labels = None
depends_on = None

forgeyard_effect = "additive"
forgeyard_note = "adds deployments.gpu_keys"


def upgrade() -> None:
    # Plain ALTER TABLE … ADD COLUMN, never batch mode (a table rebuild; see 0011_budgets).
    op.add_column('deployments', sa.Column('gpu_keys', sa.JSON(), nullable=False, server_default='[]'))


def downgrade() -> None:
    # Plain ALTER TABLE … DROP COLUMN (SQLite 3.35+), as in 0015_downloads.
    op.drop_column('deployments', 'gpu_keys')
