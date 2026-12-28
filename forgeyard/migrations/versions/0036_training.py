"""Fine-tuning (1.8.1, issue #41): training datasets, training jobs and their events; GPU hours of training jobs.

- datasets: one row per uploaded dataset (its file under the data directory), owned by a team or a person.
- training_jobs: one row per LoRA/QLoRA job, with OpenAI's fine-tuning field names (status, hyperparameters, seed,
  suffix, metadata, error).
- training_events: a job's events (message or metrics), numbered per job.
- gpu_usage_daily.training_job_id: 0 on every row at the upgrade (each one is a deployment's). A training job's rows
  will have deployment_id 0 and the job's id here, so `month_total(team_id=…)` counts training with the readers as
  they are. The column joins the unique slot index: without it two jobs of one team on one machine and GPU model
  would share one row a day. Not nullable, for the same index: NULLs are never equal in a unique index, so a
  nullable column would let two servers insert the same deployment row twice (db.add_to_row relies on the refusal).

New tables, one new column with a default, and the slot index replaced (no table rebuild: SQLite cannot reflect the
expression index of usage_daily, and batch mode is never used here). No existing row changes.

Going down deletes the GPU-hour rows of training jobs (a server before 1.8.1 would count them as a deployment "#0"),
restores the old index and drops the column and the three tables, with every dataset and job record in them. The
dataset files stay in the data directory (`datasets/`).

Revision ID: 0036_training
Revises: 0035_unpin_removed_machines
Create Date: 2026-12-26 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = '0036_training'
down_revision = '0035_unpin_removed_machines'
branch_labels = None
depends_on = None

forgeyard_effect = "additive"
forgeyard_note = "adds training datasets, jobs and events, and gpu_usage_daily.training_job_id"

OLD_SLOT = ['day', 'deployment_id', 'team_id', 'node_id', 'gpu_model']


def upgrade() -> None:
    op.create_table(
        'datasets',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('public_id', sa.String(length=40), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('filename', sa.String(length=255), nullable=False),
        sa.Column('team_id', sa.Integer(), nullable=True),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('created_by', sa.String(length=64), nullable=False),
        sa.Column('format', sa.String(length=16), nullable=False),
        sa.Column('rows', sa.Integer(), nullable=False),
        sa.Column('bytes', sa.BigInteger(), nullable=False),
        sa.Column('sha256', sa.String(length=64), nullable=False),
        sa.Column('path', sa.String(length=255), nullable=False),
        sa.Column('report', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('public_id'),
        sqlite_autoincrement=True,
    )
    op.create_index('ix_datasets_owner', 'datasets', ['team_id', 'user_id'], unique=False)
    op.create_table(
        'training_jobs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('public_id', sa.String(length=40), nullable=False),
        sa.Column('suffix', sa.String(length=64), nullable=True),
        sa.Column('base_model_id', sa.Integer(), nullable=False),
        sa.Column('base_model', sa.String(length=64), nullable=False),
        sa.Column('dataset_id', sa.Integer(), nullable=False),
        sa.Column('valid_dataset_id', sa.Integer(), nullable=True),
        sa.Column('team_id', sa.Integer(), nullable=True),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('created_by', sa.String(length=64), nullable=False),
        sa.Column('recipe', sa.String(length=40), nullable=True),
        sa.Column('method', sa.String(length=8), nullable=False),
        sa.Column('hyperparameters', sa.JSON(), nullable=False),
        sa.Column('seed', sa.Integer(), nullable=False),
        sa.Column('meta', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('preemptible', sa.Boolean(), nullable=False),
        sa.Column('workload_id', sa.Integer(), nullable=True),
        sa.Column('node_id', sa.Integer(), nullable=True),
        sa.Column('estimate', sa.JSON(), nullable=True),
        sa.Column('checkpoint_step', sa.Integer(), nullable=True),
        sa.Column('trained_tokens', sa.BigInteger(), nullable=True),
        sa.Column('adapter_model_id', sa.Integer(), nullable=True),
        sa.Column('error', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['dataset_id'], ['datasets.id']),
        sa.ForeignKeyConstraint(['valid_dataset_id'], ['datasets.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('public_id'),
        sqlite_autoincrement=True,
    )
    op.create_index('ix_training_jobs_owner', 'training_jobs', ['team_id', 'user_id'], unique=False)
    op.create_index('ix_training_jobs_status', 'training_jobs', ['status'], unique=False)
    op.create_index('ix_training_jobs_dataset_id', 'training_jobs', ['dataset_id'], unique=False)
    op.create_table(
        'training_events',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('job_id', sa.Integer(), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('level', sa.String(length=8), nullable=False),
        sa.Column('type', sa.String(length=8), nullable=False),
        sa.Column('message', sa.String(length=1000), nullable=False),
        sa.Column('data', sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(['job_id'], ['training_jobs.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_training_events_job', 'training_events', ['job_id', 'seq'], unique=True)
    op.add_column('gpu_usage_daily', sa.Column('training_job_id', sa.Integer(), nullable=False, server_default='0'))
    op.drop_index('ix_gpu_usage_daily_slot', table_name='gpu_usage_daily')
    op.create_index('ix_gpu_usage_daily_slot', 'gpu_usage_daily', [*OLD_SLOT, 'training_job_id'], unique=True)


def downgrade() -> None:
    op.execute('DELETE FROM gpu_usage_daily WHERE training_job_id <> 0')
    op.drop_index('ix_gpu_usage_daily_slot', table_name='gpu_usage_daily')
    op.create_index('ix_gpu_usage_daily_slot', 'gpu_usage_daily', OLD_SLOT, unique=True)
    # SQLite (3.35+) drops a column that no index names without a rebuild.
    op.drop_column('gpu_usage_daily', 'training_job_id')
    op.drop_index('ix_training_events_job', table_name='training_events')
    op.drop_table('training_events')
    op.drop_index('ix_training_jobs_dataset_id', table_name='training_jobs')
    op.drop_index('ix_training_jobs_status', table_name='training_jobs')
    op.drop_index('ix_training_jobs_owner', table_name='training_jobs')
    op.drop_table('training_jobs')
    op.drop_index('ix_datasets_owner', table_name='datasets')
    op.drop_table('datasets')
