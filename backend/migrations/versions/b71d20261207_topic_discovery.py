"""Persist topic discovery runs and suggestions."""

from alembic import op
import sqlalchemy as sa

revision = "b71d20261207"
down_revision = "f16a20261116"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "topic_discovery_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("day", sa.Date(), nullable=False, unique=True),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("error", sa.Text()),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "topic_suggestions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("topic_discovery_runs.id"), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("query", sa.String(300), nullable=False),
        sa.Column("category", sa.String(40), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("search_id", sa.String(36), sa.ForeignKey("discovery_searches.id")),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
    )


def downgrade():
    op.drop_table("topic_suggestions")
    op.drop_table("topic_discovery_runs")
