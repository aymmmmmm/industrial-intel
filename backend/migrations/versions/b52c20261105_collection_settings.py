"""Persist the administrator's automatic generation limit."""

from alembic import op
import sqlalchemy as sa

revision = "b52c20261105"
down_revision = "63423bcd5f70"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "collection_settings",
        sa.Column("id", sa.String(20), primary_key=True),
        sa.Column("daily_generation_limit", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
    )

    op.create_table(
        "collection_batches",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("requested_by", sa.String(36), sa.ForeignKey("members.id"), nullable=False),
        sa.Column("item_ids", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("collection_batches")
    op.drop_table("collection_settings")
