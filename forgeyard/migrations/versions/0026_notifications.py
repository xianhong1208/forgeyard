"""Notifications (1.6.4, issue #191): where alerts go, their state, and what was sent.

- notify_channels: a Discord, Slack or Teams channel, a Telegram chat, LINE users, e-mail addresses, a webhook, an ntfy
  topic or a PagerDuty service. `config` is what is not secret; `secret` (encrypted with the server's secret key, bound
  to "notify_channels.secret") is the rest: webhook URLs with their tokens, bot and access tokens, the SMTP password,
  a webhook's signing secret and header values. Also the event kinds it takes (NULL: every kind that is on), its
  language (en, zh-TW), whether private addresses are allowed (inside your network), a daily quiet window, and the
  last success and the last (redacted) error.
- notify_alerts: an alert's state (`kind@scope`, unique), so a server restart neither sends an alert again nor loses
  one.
- notify_deliveries: one message to one channel, the outbox and the 30-day log; deleted with its channel. Indexes:
  (status, next_at) for the sender, (created_at) for the hourly prune, (channel_id, id) for one channel's log.

Ids are never given out twice (AUTOINCREMENT on SQLite, as STABLE_IDS). New tables only: no existing row changes. The
per-kind settings and the heartbeat URL are `server_settings` rows (`notify.kinds`, `notify.heartbeat`) written when
an admin changes them; without them the built-in defaults apply. Going down drops the three tables, and those rows.

Revision ID: 0026_notifications
Revises: 0025_request_log
Create Date: 2026-11-30 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = '0026_notifications'
down_revision = '0025_request_log'
branch_labels = None
depends_on = None

forgeyard_effect = "additive"
forgeyard_note = "adds the notification tables"


def upgrade() -> None:
    op.create_table(
        'notify_channels',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=64), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('config', sa.JSON(), nullable=False),
        sa.Column('secret', sa.Text(), nullable=True),
        sa.Column('kinds', sa.JSON(), nullable=True),
        sa.Column('language', sa.String(length=8), nullable=False),
        sa.Column('inside_network', sa.Boolean(), nullable=False),
        sa.Column('quiet', sa.JSON(), nullable=True),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('created_by', sa.String(length=64), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_ok_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_error_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_error', sa.String(length=300), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name'),
        sqlite_autoincrement=True,
    )
    op.create_table(
        'notify_alerts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('key', sa.String(length=160), nullable=False),
        sa.Column('kind', sa.String(length=48), nullable=False),
        sa.Column('scope', sa.String(length=100), nullable=False),
        sa.Column('severity', sa.String(length=8), nullable=False),
        sa.Column('state', sa.String(length=10), nullable=False),
        sa.Column('facts', sa.JSON(), nullable=False),
        sa.Column('since_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('fired_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_sent_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('flaps', sa.Integer(), nullable=False),
        sa.Column('muted_until', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('key'),
        sqlite_autoincrement=True,
    )
    op.create_table(
        'notify_deliveries',
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=False),
        sa.Column('alert_id', sa.Integer(), nullable=True),
        sa.Column('channel_id', sa.Integer(), nullable=False),
        sa.Column('event', sa.String(length=10), nullable=False),
        sa.Column('status', sa.String(length=8), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('next_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('error', sa.String(length=300), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['channel_id'], ['notify_channels.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sqlite_autoincrement=True,
    )
    op.create_index('ix_notify_deliveries_due', 'notify_deliveries', ['status', 'next_at'])
    op.create_index('ix_notify_deliveries_created', 'notify_deliveries', ['created_at'])
    op.create_index('ix_notify_deliveries_channel', 'notify_deliveries', ['channel_id', 'id'])


def downgrade() -> None:
    op.drop_index('ix_notify_deliveries_channel', table_name='notify_deliveries')
    op.drop_index('ix_notify_deliveries_created', table_name='notify_deliveries')
    op.drop_index('ix_notify_deliveries_due', table_name='notify_deliveries')
    op.drop_table('notify_deliveries')
    op.drop_table('notify_alerts')
    op.drop_table('notify_channels')
    op.execute("DELETE FROM server_settings WHERE key IN ('notify.kinds', 'notify.heartbeat')")
