"""Machines hold their identity in a key pair (1.7.1, issue #466).

- nodes.public_key: the machine's Ed25519 public key (base64url of its 32 bytes), unique. Empty for every machine at
  the upgrade: agents keep their bearer credential until an agent of 1.7.1 or later connects with it and registers a
  key, which clears credential_hash. Agents that are not updated keep working with their credential.

Going down drops the column; a machine that had registered a key has no credential then and must join again.

Revision ID: 0033_node_public_key
Revises: 0032_node_teams
Create Date: 2026-12-22 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = '0033_node_public_key'
down_revision = '0032_node_teams'
branch_labels = None
depends_on = None

forgeyard_effect = "additive"
forgeyard_note = "adds nodes.public_key (machines that registered a key pair)"


def upgrade() -> None:
    # Plain ALTER TABLE … ADD COLUMN, never batch mode (a table rebuild; see 0011_budgets); a unique index, which
    # SQLite can add to an existing table, instead of a unique constraint, which it cannot.
    op.add_column('nodes', sa.Column('public_key', sa.String(length=64), nullable=True))
    op.create_index('ix_nodes_public_key', 'nodes', ['public_key'], unique=True)


def downgrade() -> None:
    op.drop_index('ix_nodes_public_key', table_name='nodes')
    op.drop_column('nodes', 'public_key')
