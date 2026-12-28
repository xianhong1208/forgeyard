"""Training datasets imported from the Hugging Face Hub (1.8.2, issue #611): where an import came from.

- datasets.source_repo, source_commit, source_split, source_mapping, source_license: the dataset repository, the
  commit it was read at, the split (`<config>/<split>` for a config other than the default), the column mapping
  (JSON) and the licence its card declares. Empty on every row at the upgrade (each one is an uploaded file) and on
  every upload after it.

Plain ADD COLUMN, nullable, no default: no existing row changes and no table is rebuilt. Going down drops the five
columns; imported datasets stay as ordinary datasets (their files and rows are kept) without their source.

Revision ID: 0037_dataset_source
Revises: 0036_training
Create Date: 2026-12-28 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = '0037_dataset_source'
down_revision = '0036_training'
branch_labels = None
depends_on = None

forgeyard_effect = "additive"
forgeyard_note = "adds datasets.source_* (training datasets imported from the Hugging Face Hub)"

COLUMNS = ('source_repo', 'source_commit', 'source_split', 'source_mapping', 'source_license')


def upgrade() -> None:
    # Plain ALTER TABLE … ADD COLUMN, never batch mode (a table rebuild; see 0011_budgets).
    op.add_column('datasets', sa.Column('source_repo', sa.String(length=200), nullable=True))
    op.add_column('datasets', sa.Column('source_commit', sa.String(length=40), nullable=True))
    op.add_column('datasets', sa.Column('source_split', sa.String(length=200), nullable=True))
    op.add_column('datasets', sa.Column('source_mapping', sa.JSON(), nullable=True))
    op.add_column('datasets', sa.Column('source_license', sa.String(length=64), nullable=True))


def downgrade() -> None:
    for name in reversed(COLUMNS):
        op.drop_column('datasets', name)
