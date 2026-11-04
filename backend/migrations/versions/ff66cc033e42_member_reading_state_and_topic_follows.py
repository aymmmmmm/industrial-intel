"""member reading state and topic follows

Revision: ff66cc033e42
"""

from alembic import op
import sqlalchemy as sa


revision = "ff66cc033e42"
down_revision = "6b2da202ff76"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "reader_preferences",
        sa.Column("member_id", sa.String(length=36), nullable=False),
        sa.Column("daily", sa.Boolean(), nullable=False),
        sa.Column("major", sa.Boolean(), nullable=False),
        sa.Column("weekly", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
        ),
        sa.PrimaryKeyConstraint("member_id"),
    )
    op.create_table(
        "topic_follows",
        sa.Column("member_id", sa.String(length=36), nullable=False),
        sa.Column("topic_id", sa.String(length=120), nullable=False),
        sa.Column("topic", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
        ),
        sa.PrimaryKeyConstraint("member_id", "topic_id"),
    )
    op.create_table(
        "reader_article_states",
        sa.Column("member_id", sa.String(length=36), nullable=False),
        sa.Column("article_id", sa.String(length=36), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("favorite_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["article_id"],
            ["articles.id"],
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
        ),
        sa.PrimaryKeyConstraint("member_id", "article_id"),
    )


def downgrade():
    op.drop_table("reader_article_states")
    op.drop_table("topic_follows")
    op.drop_table("reader_preferences")
