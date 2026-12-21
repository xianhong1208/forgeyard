"""The request log (1.6.3, issue #40): one row per gateway request, metadata only.

- request_log: when, the answer's X-Request-Id, who sent it (source, key, team, person), the endpoint and model, where it
  was served (deployment, machine, replica, or a provider model as `pm:<id>`), the tier, why it spilled, the HTTP status
  and Forgeyard's own error code, tokens, latency, first byte, time spent waiting, body sizes, cost, and the client's
  address only while an admin turned that on. Never the prompt, the output, headers, query strings or error text.
  No foreign keys (rows outlive keys, teams, people, deployments and machines); AUTOINCREMENT on SQLite, so an id is
  never given out twice, even after every row was pruned.
- Indexes: (at), (key_id, at), (team_id, at).

A new table: no existing row changes. Its settings (on, retention days, client address) are `server_settings` rows
written when an admin changes them; without them the log is on and keeps 7 days. Going down drops the table and the
rows in it.

Revision ID: 0025_request_log
Revises: 0024_stable_ids
Create Date: 2026-11-29 18:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = '0025_request_log'
down_revision = '0024_stable_ids'
branch_labels = None
depends_on = None

forgeyard_effect = "additive"
forgeyard_note = "adds the request_log table"


def upgrade() -> None:
    op.create_table(
        'request_log',
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=False),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('request_id', sa.String(length=26), nullable=False),
        sa.Column('source', sa.String(length=8), nullable=False),
        sa.Column('key_id', sa.Integer(), nullable=False),
        sa.Column('team_id', sa.Integer(), nullable=True),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('endpoint', sa.String(length=24), nullable=False),
        sa.Column('model', sa.String(length=128), nullable=False),
        sa.Column('deployment_id', sa.Integer(), nullable=True),
        sa.Column('node_id', sa.Integer(), nullable=True),
        sa.Column('replica_id', sa.Integer(), nullable=True),
        sa.Column('target', sa.String(length=32), nullable=False),
        sa.Column('tier', sa.SmallInteger(), nullable=True),
        sa.Column('spilled', sa.String(length=16), nullable=True),
        sa.Column('stream', sa.Boolean(), nullable=False),
        sa.Column('status', sa.SmallInteger(), nullable=False),
        sa.Column('error_code', sa.String(length=48), nullable=True),
        sa.Column('prompt_tokens', sa.Integer(), nullable=False),
        sa.Column('completion_tokens', sa.Integer(), nullable=False),
        sa.Column('cached_tokens', sa.Integer(), nullable=False),
        sa.Column('reasoning_tokens', sa.Integer(), nullable=False),
        sa.Column('latency_ms', sa.Integer(), nullable=False),
        sa.Column('first_byte_ms', sa.Integer(), nullable=True),
        sa.Column('wait_ms', sa.Integer(), nullable=False),
        sa.Column('bytes_in', sa.BigInteger(), nullable=False),
        sa.Column('bytes_out', sa.BigInteger(), nullable=False),
        sa.Column('cost_micros', sa.BigInteger(), nullable=False),
        sa.Column('ip', sa.String(length=45), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sqlite_autoincrement=True,
    )
    op.create_index('ix_request_log_at', 'request_log', ['at'])
    op.create_index('ix_request_log_key_at', 'request_log', ['key_id', 'at'])
    op.create_index('ix_request_log_team_at', 'request_log', ['team_id', 'at'])


def downgrade() -> None:
    op.drop_index('ix_request_log_team_at', table_name='request_log')
    op.drop_index('ix_request_log_key_at', table_name='request_log')
    op.drop_index('ix_request_log_at', table_name='request_log')
    op.drop_table('request_log')
