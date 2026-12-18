"""Batches (1.6.6, issue #192): OpenAI's Files and Batch APIs, run by the gateway on spare slots.

- batch_files: a file uploaded to /v1/files (purpose `batch`) or written by a batch (`batch_output`: its output and
  error files). Who it belongs to (the API key, its person or its team), its name, size, lines and SHA-256, where it
  is under the data directory, and when it expires. The content is on disk (data_dir/batches, mode 0600), never in
  the database. `deleted_at`: the file was deleted (by its owner, or when it expired); the row stays a while for the
  batches that name it. Index: (owner_key_id, created_at) for a key's listing.
- batches: a batch of requests (/v1/batches): its key, person and team, endpoint and model, its input, output and
  error files, the completion window, the status and its eight times plus when it expires, the line counts and the
  token totals, up to 100 errors, up to 16 metadata pairs, and whether it woke its deployment. No per-line rows: a
  line's result lives in the output or error file. Indexes: (key_id, created_at), (status).
- request_log.batch_id: the batch a request-log row came from (NULL for a live request), with a partial index on the
  rows that have one, so building it on a large request log does not hold its writes on PostgreSQL.

No foreign key to keys, people or teams (rows outlive them, as video_jobs); the file ids of a batch point at
batch_files. Ids are never given out twice (AUTOINCREMENT on SQLite, as STABLE_IDS). New tables and one nullable
column: no existing row changes. Going down drops the two tables, the column and its index (the files under
data_dir/batches stay on disk; delete the folder by hand).

Revision ID: 0027_batches
Revises: 0026_notifications
Create Date: 2026-12-01 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = '0027_batches'
down_revision = '0026_notifications'
branch_labels = None
depends_on = None

forgeyard_effect = "additive"
forgeyard_note = "adds the batch tables"


def upgrade() -> None:
    op.create_table(
        'batch_files',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('public_id', sa.String(length=40), nullable=False),
        sa.Column('owner_key_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('team_id', sa.Integer(), nullable=True),
        sa.Column('purpose', sa.String(length=16), nullable=False),
        sa.Column('filename', sa.String(length=255), nullable=False),
        sa.Column('bytes', sa.BigInteger(), nullable=False),
        sa.Column('lines', sa.Integer(), nullable=False),
        sa.Column('sha256', sa.String(length=64), nullable=False),
        sa.Column('path', sa.String(length=255), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('public_id'),
        sqlite_autoincrement=True,
    )
    op.create_index('ix_batch_files_owner', 'batch_files', ['owner_key_id', 'created_at'])
    op.create_table(
        'batches',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('public_id', sa.String(length=40), nullable=False),
        sa.Column('key_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('team_id', sa.Integer(), nullable=True),
        sa.Column('endpoint', sa.String(length=32), nullable=False),
        sa.Column('model', sa.String(length=128), nullable=False),
        sa.Column('input_file_id', sa.Integer(), nullable=False),
        sa.Column('output_file_id', sa.Integer(), nullable=True),
        sa.Column('error_file_id', sa.Integer(), nullable=True),
        sa.Column('completion_window', sa.String(length=16), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('in_progress_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finalizing_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('failed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expired_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('cancelling_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('total', sa.Integer(), nullable=False),
        sa.Column('completed', sa.Integer(), nullable=False),
        sa.Column('failed', sa.Integer(), nullable=False),
        sa.Column('prompt_tokens', sa.BigInteger(), nullable=False),
        sa.Column('completion_tokens', sa.BigInteger(), nullable=False),
        sa.Column('cached_tokens', sa.BigInteger(), nullable=False),
        sa.Column('reasoning_tokens', sa.BigInteger(), nullable=False),
        sa.Column('errors', sa.JSON(), nullable=True),
        sa.Column('metadata', sa.JSON(), nullable=True),
        sa.Column('woken', sa.Boolean(), nullable=False),
        sa.Column('output_expires_seconds', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['input_file_id'], ['batch_files.id']),
        sa.ForeignKeyConstraint(['output_file_id'], ['batch_files.id']),
        sa.ForeignKeyConstraint(['error_file_id'], ['batch_files.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('public_id'),
        sqlite_autoincrement=True,
    )
    op.create_index('ix_batches_key', 'batches', ['key_id', 'created_at'])
    op.create_index('ix_batches_status', 'batches', ['status'])
    # Plain ALTER TABLE on both databases (SQLite 3.35+ drops a column in place): a batch rebuild of request_log would
    # lose its AUTOINCREMENT (STABLE_IDS).
    op.add_column('request_log', sa.Column('batch_id', sa.Integer(), nullable=True))
    op.create_index('ix_request_log_batch', 'request_log', ['batch_id'],
                    sqlite_where=sa.text('batch_id IS NOT NULL'), postgresql_where=sa.text('batch_id IS NOT NULL'))


def downgrade() -> None:
    op.drop_index('ix_request_log_batch', table_name='request_log')
    op.drop_column('request_log', 'batch_id')
    op.drop_index('ix_batches_status', table_name='batches')
    op.drop_index('ix_batches_key', table_name='batches')
    op.drop_table('batches')
    op.drop_index('ix_batch_files_owner', table_name='batch_files')
    op.drop_table('batch_files')
