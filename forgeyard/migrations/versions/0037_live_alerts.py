"""Alerts streamed to the console as they happen, and acknowledged (1.8.2, issue #479).

- notify_alerts.changed_at: when the alert last changed (any write to its row: the evaluator, a mute, an
  acknowledgement), indexed. Every server reads the rows changed since its last look while someone watches its stream.
  NULL on every row at the upgrade: a row gets one at its next change, and a stream's first snapshot reads the table
  as it is.
- notify_alerts.acked_at and acked_by: an admin marked the alert as handled, and who (users.id). NULL on every row at
  the upgrade. Cleared when the alert resolves or fires again.

The foreign key has no ON DELETE action (NO ACTION, as models.base_model_id): deleting an account clears its
acknowledgements first (forgeyard/api/users.py).

Going down drops the three columns: acknowledgements are lost.

Revision ID: 0037_live_alerts
Revises: 0036_training
Create Date: 2026-12-28 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = '0037_live_alerts'
down_revision = '0036_training'
branch_labels = None
depends_on = None

forgeyard_effect = "additive"
forgeyard_note = "adds notify_alerts.changed_at, acked_at and acked_by (live alerts and acknowledgements)"


def upgrade() -> None:
    # Plain ALTER TABLE … ADD COLUMN with its REFERENCES clause on SQLite, never batch mode (a table rebuild; see
    # 0034_lora_adapters); a named foreign key on PostgreSQL.
    op.add_column('notify_alerts', sa.Column('changed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('notify_alerts', sa.Column('acked_at', sa.DateTime(timezone=True), nullable=True))
    if op.get_bind().dialect.name == 'sqlite':
        op.execute('ALTER TABLE notify_alerts ADD COLUMN acked_by INTEGER REFERENCES users (id)')
    else:
        op.add_column('notify_alerts', sa.Column('acked_by', sa.Integer(), nullable=True))
        op.create_foreign_key('fk_notify_alerts_acked_by_users', 'notify_alerts', 'users', ['acked_by'], ['id'])
    op.create_index('ix_notify_alerts_changed_at', 'notify_alerts', ['changed_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_notify_alerts_changed_at', table_name='notify_alerts')
    if op.get_bind().dialect.name != 'sqlite':
        op.drop_constraint('fk_notify_alerts_acked_by_users', 'notify_alerts', type_='foreignkey')
    op.drop_column('notify_alerts', 'acked_by')
    op.drop_column('notify_alerts', 'acked_at')
    op.drop_column('notify_alerts', 'changed_at')
