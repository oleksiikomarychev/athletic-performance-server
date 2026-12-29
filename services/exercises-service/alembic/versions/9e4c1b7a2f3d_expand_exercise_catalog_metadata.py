"""expand exercise catalog metadata and search indexes"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "9e4c1b7a2f3d"
down_revision = "8dcae771c7a8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_columns = {col["name"] for col in inspector.get_columns("exercise_list")}
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("exercise_list")}

    json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")

    columns_to_add = [
        sa.Column("image_url", sa.String(length=512), nullable=True),
        sa.Column("external_source", sa.String(length=64), nullable=True),
        sa.Column("external_id", sa.String(length=64), nullable=True),
        sa.Column("media_id", sa.String(length=64), nullable=True),
        sa.Column("attribution", sa.String(length=255), nullable=True),
        sa.Column("equipment_detail", sa.String(length=64), nullable=True),
        sa.Column("catalog_tier", sa.String(length=16), nullable=False, server_default="extended"),
        sa.Column("name_i18n", json_type, nullable=True),
        sa.Column("aliases", json_type, nullable=True),
        sa.Column("instructions", json_type, nullable=True),
        sa.Column("instruction_steps", json_type, nullable=True),
        sa.Column("search_text", sa.Text(), nullable=True),
    ]
    for col in columns_to_add:
        if col.name not in existing_columns:
            op.add_column("exercise_list", col)

    op.execute(sa.text("UPDATE exercise_list SET catalog_tier = 'core', search_text = lower(coalesce(name, ''))"))

    for idx_name, col_name in [
        ("ix_exercise_list_catalog_tier", "catalog_tier"),
        ("ix_exercise_list_equipment_detail", "equipment_detail"),
        ("ix_exercise_list_movement_type", "movement_type"),
        ("ix_exercise_list_region", "region"),
    ]:
        if idx_name not in existing_indexes:
            op.create_index(idx_name, "exercise_list", [col_name], unique=False)

    if "uq_exercise_list_external_source_id" not in existing_indexes:
        op.create_index(
            "uq_exercise_list_external_source_id",
            "exercise_list",
            ["external_source", "external_id"],
            unique=True,
            postgresql_where=sa.text("external_source IS NOT NULL AND external_id IS NOT NULL"),
            sqlite_where=sa.text("external_source IS NOT NULL AND external_id IS NOT NULL"),
        )

    if op.get_context().dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_exercise_list_search_text_gin "
            "ON exercise_list USING gin (search_text gin_trgm_ops)"
        )


def downgrade() -> None:
    if op.get_context().dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_exercise_list_search_text_gin")

    op.drop_index("uq_exercise_list_external_source_id", table_name="exercise_list")
    op.drop_index("ix_exercise_list_region", table_name="exercise_list")
    op.drop_index("ix_exercise_list_movement_type", table_name="exercise_list")
    op.drop_index("ix_exercise_list_equipment_detail", table_name="exercise_list")
    op.drop_index("ix_exercise_list_catalog_tier", table_name="exercise_list")

    op.drop_column("exercise_list", "search_text")
    op.drop_column("exercise_list", "instruction_steps")
    op.drop_column("exercise_list", "instructions")
    op.drop_column("exercise_list", "aliases")
    op.drop_column("exercise_list", "name_i18n")
    op.drop_column("exercise_list", "catalog_tier")
    op.drop_column("exercise_list", "equipment_detail")
    op.drop_column("exercise_list", "attribution")
    op.drop_column("exercise_list", "media_id")
    op.drop_column("exercise_list", "external_id")
    op.drop_column("exercise_list", "external_source")
    op.drop_column("exercise_list", "image_url")
