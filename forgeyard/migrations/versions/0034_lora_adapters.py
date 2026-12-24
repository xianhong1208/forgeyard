"""LoRA adapters (1.7.2, issue #471).

- models.base_model_id: a catalog adapter (task "adapter") names the catalog model it was trained on (a base model
  that adapters name cannot be deleted while they are there). NULL for every model at the upgrade.
- gateway_routes.adapter_deployment_id and adapter_id: a route that serves one adapter of a deployment under its own
  name (deleting the deployment deletes these routes first; the adapter stays in the catalog while a route serves it).
  NULL for every route at the upgrade, so every route works as before; `deployment_id` keeps meaning the deployment's
  own route.

The foreign keys have no ON DELETE action (NO ACTION, as deployments.team_id): SQLAlchemy does not read one from a
column's own REFERENCES clause on SQLite, which is the only way to add a foreign key there without a table rebuild.

Going down drops the three columns. The routes of adapters (with their targets) are deleted first: their deployments
then serve the base model only, after their next restart. The catalog's adapters are deleted too: a server before
1.7.2 knows no task "adapter".

Revision ID: 0034_lora_adapters
Revises: 0033_node_public_key
Create Date: 2026-12-23 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = '0034_lora_adapters'
down_revision = '0033_node_public_key'
branch_labels = None
depends_on = None

forgeyard_effect = "additive"
forgeyard_note = "adds models.base_model_id and the adapter columns of gateway_routes (LoRA adapters)"


def upgrade() -> None:
    # Plain ALTER TABLE … ADD COLUMN with its REFERENCES clause on SQLite, never batch mode (a table rebuild; see
    # 0011_budgets and 0022_teams); a named foreign key on PostgreSQL.
    if op.get_bind().dialect.name == 'sqlite':
        op.execute('ALTER TABLE models ADD COLUMN base_model_id INTEGER REFERENCES models (id)')
        op.execute('ALTER TABLE gateway_routes ADD COLUMN adapter_deployment_id INTEGER REFERENCES deployments (id)')
        op.execute('ALTER TABLE gateway_routes ADD COLUMN adapter_id INTEGER REFERENCES models (id)')
    else:
        op.add_column('models', sa.Column('base_model_id', sa.Integer(), nullable=True))
        op.create_foreign_key('fk_models_base_model_id_models', 'models', 'models', ['base_model_id'], ['id'])
        op.add_column('gateway_routes', sa.Column('adapter_deployment_id', sa.Integer(), nullable=True))
        op.create_foreign_key('fk_gateway_routes_adapter_deployment_id_deployments', 'gateway_routes', 'deployments',
                              ['adapter_deployment_id'], ['id'])
        op.add_column('gateway_routes', sa.Column('adapter_id', sa.Integer(), nullable=True))
        op.create_foreign_key('fk_gateway_routes_adapter_id_models', 'gateway_routes', 'models', ['adapter_id'], ['id'])
    op.create_index('ix_models_base_model_id', 'models', ['base_model_id'], unique=False)
    op.create_index('ix_gateway_routes_adapter_deployment_id', 'gateway_routes', ['adapter_deployment_id'],
                    unique=False)
    op.create_index('ix_gateway_routes_adapter_id', 'gateway_routes', ['adapter_id'], unique=False)


def downgrade() -> None:
    op.execute('DELETE FROM route_targets WHERE route_id IN '
               '(SELECT id FROM gateway_routes WHERE adapter_deployment_id IS NOT NULL)')
    op.execute('DELETE FROM gateway_routes WHERE adapter_deployment_id IS NOT NULL')
    op.execute('UPDATE models SET base_model_id = NULL')
    op.execute("DELETE FROM models WHERE task = 'adapter'")
    op.drop_index('ix_gateway_routes_adapter_id', table_name='gateway_routes')
    op.drop_index('ix_gateway_routes_adapter_deployment_id', table_name='gateway_routes')
    op.drop_index('ix_models_base_model_id', table_name='models')
    if op.get_bind().dialect.name != 'sqlite':
        op.drop_constraint('fk_gateway_routes_adapter_id_models', 'gateway_routes', type_='foreignkey')
        op.drop_constraint('fk_gateway_routes_adapter_deployment_id_deployments', 'gateway_routes',
                           type_='foreignkey')
        op.drop_constraint('fk_models_base_model_id_models', 'models', type_='foreignkey')
    # SQLite (3.35+) drops a column together with its own REFERENCES clause, without a rebuild.
    op.drop_column('gateway_routes', 'adapter_id')
    op.drop_column('gateway_routes', 'adapter_deployment_id')
    op.drop_column('models', 'base_model_id')
