"""Require a new password for provisioned reading accounts."""

from alembic import op
import sqlalchemy as sa

revision = "a917e340b128"
down_revision = "4366408af16c"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "members", sa.Column("must_change_password", sa.Boolean(), nullable=False, server_default=sa.false())
    )


def downgrade():
    op.drop_column("members", "must_change_password")
