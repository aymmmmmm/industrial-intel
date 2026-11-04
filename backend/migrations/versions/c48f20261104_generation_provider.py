"""Freeze the provider for article and digest generation tasks."""
from alembic import op
import sqlalchemy as sa
revision = "c48f20261104"
down_revision = "a917e340b128"
branch_labels = None
depends_on = None

def upgrade():
    for table in ("generation_tasks", "digest_tasks"):
        op.add_column(table, sa.Column("provider", sa.String(20), nullable=False, server_default="codex"))

def downgrade():
    for table in ("digest_tasks", "generation_tasks"):
        op.drop_column(table, "provider")
