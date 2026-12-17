"""Usage per deployment (1.7.0, issue #458).

- usage_daily: the deployment joins the row's slot (unique index ix_usage_daily_slot), as coalesce(deployment_id, 0)
  so rows without a deployment (cloud targets, requests refused before a deployment was chosen) still make one slot.
  Before, two local deployments under one served name shared one row a day, and the row kept the deployment of the
  last request. Stored rows are not changed: the old slot is part of the new one, so no two rows can collide, and the
  readers sum rows. A row from before keeps its mixed counts (which deployment served what was not stored).

Only the index is replaced; the table is never rebuilt (no batch mode). SQLite cannot reflect an expression index, so
a batch-mode rebuild of usage_daily in a later migration would drop this index without a word.

Revision ID: 0030_usage_per_deployment
Revises: 0029_gpu_choice
Create Date: 2026-12-17 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = '0030_usage_per_deployment'
down_revision = '0029_gpu_choice'
branch_labels = None
depends_on = None

forgeyard_effect = "additive"
forgeyard_note = "replaces the unique index of usage_daily (no row changes)"

OLD_SLOT = ['day', 'source', 'key_id', 'user_id', 'model', 'target']
# Columns that are not counts: the slot, the row's id and labels, the deployment and the team (the key decides it).
NOT_COUNTS = {'id', 'username', 'deployment_id', 'team_id', 'latency_buckets', *OLD_SLOT}


def upgrade() -> None:
    op.drop_index('ix_usage_daily_slot', table_name='usage_daily')
    op.create_index('ix_usage_daily_slot', 'usage_daily', [*OLD_SLOT, sa.text('coalesce(deployment_id, 0)')],
                    unique=True)


def downgrade() -> None:
    """Rows of one old slot (several deployments) are merged into one again: counts and latency buckets added, the
    deployment of the newest row kept, as 1.7.0rc3 and earlier would have written it."""
    conn = op.get_bind()
    table = sa.Table('usage_daily', sa.MetaData(), autoload_with=conn)
    counts = [c.name for c in table.columns if c.name not in NOT_COUNTS]
    slot = [table.c[name] for name in OLD_SLOT]
    dups = conn.execute(sa.select(*slot).group_by(*slot).having(sa.func.count() > 1)).all()
    for key in dups:
        rows = conn.execute(sa.select(table).where(*[col == v for col, v in zip(slot, key)])
                            .order_by(table.c.id)).mappings().all()
        keep, newest = rows[0], rows[-1]
        merged = {name: sum(r[name] or 0 for r in rows) for name in counts}
        buckets: list = []
        for r in rows:
            b = list(r['latency_buckets'] or [])
            buckets += [0] * (len(b) - len(buckets))
            buckets = [x + (b[i] if i < len(b) else 0) for i, x in enumerate(buckets)]
        conn.execute(table.delete().where(table.c.id.in_([r['id'] for r in rows[1:]])))
        conn.execute(table.update().where(table.c.id == keep['id']).values(
            **merged, latency_buckets=buckets, deployment_id=newest['deployment_id'],
            username=newest['username'] or keep['username']))
    op.drop_index('ix_usage_daily_slot', table_name='usage_daily')
    op.create_index('ix_usage_daily_slot', 'usage_daily', OLD_SLOT, unique=True)
