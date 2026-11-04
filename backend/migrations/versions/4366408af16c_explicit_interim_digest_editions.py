"""explicit interim digest editions

Revision: 4366408af16c
"""

from alembic import op
import sqlalchemy as sa


revision = "4366408af16c"
down_revision = "ff66cc033e42"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "digest_issues",
        sa.Column("edition", sa.String(length=20), server_default="scheduled", nullable=False),
    )


def downgrade():
    op.drop_column("digest_issues", "edition")
