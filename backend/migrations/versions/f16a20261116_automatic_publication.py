"""Version-bound checks for automatic article and digest publication."""

from alembic import op
import sqlalchemy as sa

revision = "f16a20261116"
down_revision = "e10d20261110"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "publication_policy",
        sa.Column("automatic_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column("publication_policy", sa.Column("automatic_start_at", sa.DateTime(timezone=True)))
    op.add_column(
        "digest_issues", sa.Column("automatic_hold", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    with op.batch_alter_table("editorial_review_tasks") as batch:
        batch.alter_column("article_id", existing_type=sa.String(36), nullable=True)
        batch.add_column(sa.Column("digest_id", sa.String(36)))
        batch.create_foreign_key("fk_review_digest", "digest_issues", ["digest_id"], ["id"])
        batch.create_unique_constraint("uq_digest_review_version", ["digest_id", "version"])
        batch.create_check_constraint("ck_review_one_target", "(article_id IS NULL) <> (digest_id IS NULL)")
        batch.create_index("ix_editorial_review_tasks_digest_id", ["digest_id"])


def downgrade():
    # Remove digest-only checks before restoring the article-only contract.
    op.execute("DELETE FROM editorial_review_tasks WHERE digest_id IS NOT NULL")
    with op.batch_alter_table("editorial_review_tasks") as batch:
        batch.drop_constraint("ck_review_one_target", type_="check")
        batch.drop_constraint("uq_digest_review_version", type_="unique")
        batch.drop_constraint("fk_review_digest", type_="foreignkey")
        batch.drop_index("ix_editorial_review_tasks_digest_id")
        batch.drop_column("digest_id")
        batch.alter_column("article_id", existing_type=sa.String(36), nullable=False)
    op.drop_column("digest_issues", "automatic_hold")
    op.drop_column("publication_policy", "automatic_start_at")
    op.drop_column("publication_policy", "automatic_enabled")
