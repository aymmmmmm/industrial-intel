"""Version-bound auxiliary source reviews."""

from alembic import op
import sqlalchemy as sa

revision = "e10d20261110"
down_revision = "d10c20261110"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "editorial_review_tasks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("article_id", sa.String(36), sa.ForeignKey("articles.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("requested_by", sa.String(36), sa.ForeignKey("members.id"), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("reasoning_effort", sa.String(20), nullable=False),
        sa.Column("source_snapshot", sa.JSON(), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("output_schema", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON()),
        sa.Column("usage", sa.JSON()),
        sa.Column("error", sa.Text()),
        sa.Column("error_code", sa.String(80)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("article_id", "version", name="uq_editorial_review_version"),
    )
    op.create_index("ix_editorial_review_tasks_article_id", "editorial_review_tasks", ["article_id"])
    op.create_index("ix_editorial_review_tasks_status", "editorial_review_tasks", ["status"])


def downgrade():
    op.drop_table("editorial_review_tasks")
