"""Keep new extraction results separate from previously cited source versions."""

from alembic import op
import sqlalchemy as sa

revision = "5e7db684c721"
down_revision = "bd33673aa514"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "document_versions", sa.Column("parser_version", sa.String(30), nullable=False, server_default="v1")
    )
    op.drop_constraint("document_versions_document_id_content_hash_key", "document_versions", type_="unique")
    op.create_unique_constraint(
        "uq_document_version_parser", "document_versions", ["document_id", "content_hash", "parser_version"]
    )


def downgrade():
    # PostgreSQL refuses the old uniqueness constraint if multiple parser versions exist.
    # The failed transaction preserves all source and evidence records.
    op.create_unique_constraint(
        "document_versions_document_id_content_hash_key", "document_versions", ["document_id", "content_hash"]
    )
    op.drop_constraint("uq_document_version_parser", "document_versions", type_="unique")
    op.drop_column("document_versions", "parser_version")
