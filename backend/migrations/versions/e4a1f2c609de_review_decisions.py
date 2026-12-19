"""Сохранение решений по проверке качества."""

from alembic import op
import sqlalchemy as sa

revision = "e4a1f2c609de"
down_revision = "c8b2b48c4f2b"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "review_decisions",
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("issue_key", sa.Text(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("data_revision", sa.BigInteger(), nullable=False),
        sa.Column("labels_revision", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"], ["datasets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("dataset_id", "issue_key"),
        sa.CheckConstraint("decision IN ('accepted', 'dismissed')", name="ck_review_decision"),
    )


def downgrade():
    op.drop_table("review_decisions")
