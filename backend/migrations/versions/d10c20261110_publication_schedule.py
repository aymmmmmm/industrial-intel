"""Reviewed article publication queue."""

from alembic import op
import sqlalchemy as sa

revision = "d10c20261110"
down_revision = "b52c20261105"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "publication_policy",
        sa.Column("id", sa.String(20), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
    )
    op.create_table(
        "publication_reviews",
        sa.Column("article_id", sa.String(36), sa.ForeignKey("articles.id"), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("relevance", sa.String(20), nullable=False),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("reviewed_by", sa.String(36), sa.ForeignKey("members.id"), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.bulk_insert(
        sa.table("publication_policy", sa.column("id", sa.String), sa.column("enabled", sa.Boolean)),
        [{"id": "team", "enabled": False}],
    )


def downgrade():
    op.drop_table("publication_reviews")
    op.drop_table("publication_policy")
