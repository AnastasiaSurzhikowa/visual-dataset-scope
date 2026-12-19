"""Persistent stability experiments.

Revision ID: f91b08d734a2
Revises: e4a1f2c609de
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "f91b08d734a2"
down_revision = "e4a1f2c609de"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "stability_runs",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("dataset_id", sa.Uuid(), sa.ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_run_id", sa.Uuid(), sa.ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("data_revision", sa.BigInteger(), nullable=False),
        sa.Column("labels_revision", sa.BigInteger(), nullable=False),
        sa.Column("config", postgresql.JSONB(), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stage", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("result_key", sa.Text(), nullable=True),
        sa.Column("metrics", postgresql.JSONB(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('pending', 'running', 'completed', 'failed')", name="ck_stability_runs_status"),
        sa.CheckConstraint("progress >= 0 AND progress <= 100", name="ck_stability_runs_progress"),
    )
    op.create_index("ix_stability_runs_dataset_id", "stability_runs", ["dataset_id"])
    op.create_index("ix_stability_runs_status", "stability_runs", ["status"])


def downgrade():
    op.drop_table("stability_runs")
