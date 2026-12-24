"""Workloads pinned to a machine that was removed are placed automatically (1.7.3, issue #533).

Before 1.7.3 removing a machine left `workloads.spec.machine_id` naming it, so the deployment waited for a machine
that no longer exists and its edit page answered 404 `machine_not_found` on every change. Since 1.7.3 the removal
unpins them; this does the same for the rows it left behind: `machine_id` becomes null, cards named by index on that
machine (`resources.gpus.indices`) become a count, and the deployment's GPU choice (`deployments.gpu_keys`) is
emptied. A workload event says so. No column changes; the environment values in the spec stay sealed (they are not
read). Going down changes nothing: the removed machine cannot be named again.

Revision ID: 0035_unpin_removed_machines
Revises: 0034_lora_adapters
Create Date: 2026-12-24 23:00:00.000000
"""

import json
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa


revision = '0035_unpin_removed_machines'
down_revision = '0034_lora_adapters'
branch_labels = None
depends_on = None

forgeyard_effect = "rewrites"
forgeyard_note = "workloads pinned to a removed machine are placed automatically"

nodes = sa.table('nodes', sa.column('id', sa.Integer))
workloads = sa.table('workloads', sa.column('id', sa.Integer), sa.column('spec', sa.JSON),
                     sa.column('updated_at', sa.DateTime(timezone=True)))
deployments = sa.table('deployments', sa.column('workload_id', sa.Integer), sa.column('gpu_keys', sa.JSON))
events = sa.table('workload_events', sa.column('workload_id', sa.Integer), sa.column('kind', sa.String),
                  sa.column('message', sa.Text), sa.column('at', sa.DateTime(timezone=True)))


def upgrade() -> None:
    conn = op.get_bind()
    known = {row.id for row in conn.execute(sa.select(nodes.c.id))}
    now = datetime.now(timezone.utc)
    for row in conn.execute(sa.select(workloads.c.id, workloads.c.spec)).all():
        spec = json.loads(row.spec) if isinstance(row.spec, str) else row.spec
        if not isinstance(spec, dict) or spec.get("machine_id") is None or spec["machine_id"] in known:
            continue
        spec = dict(spec, machine_id=None)
        gpus = (spec.get("resources") or {}).get("gpus")
        if isinstance(gpus, dict) and gpus.get("indices") is not None:
            spec["resources"] = dict(spec["resources"], gpus=dict(gpus, indices=None, count=len(gpus["indices"])))
        conn.execute(workloads.update().where(workloads.c.id == row.id).values(spec=spec, updated_at=now))
        conn.execute(deployments.update().where(deployments.c.workload_id == row.id).values(gpu_keys=[]))
        conn.execute(events.insert().values(workload_id=row.id, kind="unpinned", at=now,
                                            message="The machine it was pinned to had been removed: "
                                                    "placed automatically from now on."))


def downgrade() -> None:
    pass
