"""Machines belong to teams; operator becomes a team role (1.7.1, issue #465).

- node_teams: one row per machine and team it belongs to (many to many: a machine may serve several teams), who added
  it and when. Deleting the machine or the team deletes its rows (ON DELETE CASCADE). Every machine starts in no team:
  the shared pool, which every operator sees and deploys on (forgeyard/machines/sight.py).
- users.pool_operator: an operator of the shared pool without a team role.
- The install-wide role `operator` goes: install-wide roles are admin and user. Each operator becomes a user with
  pool_operator set, and operator (team role) in every team they were a member of (a manager stays manager). So an
  operator sees every machine and deploys on it as before (every machine is in the shared pool after the upgrade).

A team with no machine places its deployments anywhere, as before, so no deployment moves. Going down drops the table;
a user with pool_operator, or an operator in a team, becomes an install-wide operator again; team operators go back
to members.

Not `team_machines`: the enterprise package has a table of that name (its machine pools).

Revision ID: 0032_node_teams
Revises: 0031_backup_runs
Create Date: 2026-12-18 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = '0032_node_teams'
down_revision = '0031_backup_runs'
branch_labels = None
depends_on = None

forgeyard_effect = "rewrites"
forgeyard_note = "adds node_teams and users.pool_operator; install-wide operators become shared-pool and team operators"


def upgrade() -> None:
    op.create_table(
        'node_teams',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('node_id', sa.Integer(), nullable=False),
        sa.Column('team_id', sa.Integer(), nullable=False),
        sa.Column('added_by', sa.String(length=64), nullable=True),
        sa.Column('added_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['node_id'], ['nodes.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('node_id', 'team_id', name='uq_node_teams_node_team'),
    )
    op.create_index('ix_node_teams_team_id', 'node_teams', ['team_id'])
    # Plain ALTER TABLE … ADD COLUMN, never batch mode (a table rebuild; see 0011_budgets).
    op.add_column('users', sa.Column('pool_operator', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute("UPDATE team_members SET role = 'operator' WHERE role = 'member' AND user_id IN "
               "(SELECT id FROM users WHERE role = 'operator')")
    op.execute("UPDATE users SET pool_operator = true, role = 'user' WHERE role = 'operator'")


def downgrade() -> None:
    op.execute("UPDATE users SET role = 'operator' WHERE role = 'user' AND (pool_operator = true OR id IN "
               "(SELECT user_id FROM team_members WHERE role = 'operator'))")
    op.execute("UPDATE team_members SET role = 'member' WHERE role = 'operator'")
    op.drop_column('users', 'pool_operator')
    op.drop_index('ix_node_teams_team_id', table_name='node_teams')
    op.drop_table('node_teams')
