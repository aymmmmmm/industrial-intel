"""fixed source collection pipeline

Revision: 8696dbb3caf0
"""

from alembic import op
import sqlalchemy as sa


revision = "8696dbb3caf0"
down_revision = "5e7db684c721"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "collection_budgets",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("reserved", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("day"),
    )
    op.create_table(
        "collection_plans",
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("requested_by", sa.String(length=36), nullable=False),
        sa.Column("next_check_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["members.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_index(
        op.f("ix_collection_plans_next_check_at"), "collection_plans", ["next_check_at"], unique=False
    )
    op.create_table(
        "collection_runs",
        sa.Column("plan_id", sa.String(length=36), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("discovered", sa.Integer(), nullable=False),
        sa.Column("duplicates", sa.Integer(), nullable=False),
        sa.Column("raw_path", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["collection_plans.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_collection_runs_plan_id"), "collection_runs", ["plan_id"], unique=False)
    op.create_index(op.f("ix_collection_runs_status"), "collection_runs", ["status"], unique=False)
    op.create_table(
        "collection_items",
        sa.Column("plan_id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("identity_key", sa.String(length=64), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("listed_date", sa.Date(), nullable=True),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("import_id", sa.String(length=36), nullable=True),
        sa.Column("generation_id", sa.String(length=36), nullable=True),
        sa.Column("duplicate_of", sa.String(length=36), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["duplicate_of"],
            ["collection_items.id"],
        ),
        sa.ForeignKeyConstraint(
            ["generation_id"],
            ["generation_tasks.id"],
        ),
        sa.ForeignKeyConstraint(
            ["import_id"],
            ["import_tasks.id"],
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["collection_plans.id"],
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["collection_runs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("identity_key"),
    )
    op.create_index(op.f("ix_collection_items_plan_id"), "collection_items", ["plan_id"], unique=False)
    op.create_index(op.f("ix_collection_items_status"), "collection_items", ["status"], unique=False)
    op.create_table(
        "collection_content",
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("item_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["collection_items.id"],
        ),
        sa.PrimaryKeyConstraint("fingerprint"),
        sa.UniqueConstraint("item_id"),
    )


def downgrade():
    op.drop_table("collection_content")
    op.drop_index(op.f("ix_collection_items_status"), table_name="collection_items")
    op.drop_index(op.f("ix_collection_items_plan_id"), table_name="collection_items")
    op.drop_table("collection_items")
    op.drop_index(op.f("ix_collection_runs_status"), table_name="collection_runs")
    op.drop_index(op.f("ix_collection_runs_plan_id"), table_name="collection_runs")
    op.drop_table("collection_runs")
    op.drop_index(op.f("ix_collection_plans_next_check_at"), table_name="collection_plans")
    op.drop_table("collection_plans")
    op.drop_table("collection_budgets")
