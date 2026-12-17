"""Scheduled backups (1.7.2, issue #195): one row per backup the server made or tried.

- backup_runs: what kind of run (`scheduled`, `manual` from the console, `cli`; an extension adds its own kinds, such
  as an upload or a restore rehearsal), when it started and finished, whether it worked, the archive's file name,
  size and SHA-256, who started it, and `detail` (the error, how long it took, whether the database was in it). No
  foreign keys; AUTOINCREMENT on SQLite.

A new table: no existing row changes. The backup settings are `server_settings` rows written by the code when an admin
sets them (forgeyard/backup/): `backup_key` (the passphrase's key, sealed with the secret key), `backup_schedule`,
`ca_fingerprint` (written on the first start from the CA already in data/tls) and `restored` (after a restore). Going
down drops the table and its rows; the settings rows stay, and an older server ignores them.

Revision ID: 0031_backup_runs
Revises: 0030_usage_per_deployment
Create Date: 2026-12-17 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = '0031_backup_runs'
down_revision = '0030_usage_per_deployment'
branch_labels = None
depends_on = None

forgeyard_effect = "additive"
forgeyard_note = "adds the backup_runs table"


def upgrade() -> None:
    op.create_table(
        'backup_runs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ok', sa.Boolean(), nullable=True),
        sa.Column('file', sa.String(length=255), nullable=True),
        sa.Column('bytes', sa.BigInteger(), nullable=True),
        sa.Column('sha256', sa.String(length=64), nullable=True),
        sa.Column('by', sa.String(length=64), nullable=True),
        sa.Column('detail', sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sqlite_autoincrement=True,
    )
    op.create_index('ix_backup_runs_started_at', 'backup_runs', ['started_at'])


def downgrade() -> None:
    op.drop_index('ix_backup_runs_started_at', table_name='backup_runs')
    op.drop_table('backup_runs')
