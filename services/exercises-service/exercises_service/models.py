from __future__ import annotations

from sqlalchemy import JSON, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base

_JSONB = JSON().with_variant(JSONB(), "postgresql")


class ExerciseList(Base, AsyncAttrs):
    """Database model for an exercise definition in the catalog."""

    __tablename__ = "exercise_list"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    muscle_group: Mapped[str | None] = mapped_column(String(255), nullable=True)
    equipment: Mapped[str | None] = mapped_column(String(255), nullable=True)
    equipment_detail: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_muscles: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    synergist_muscles: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    movement_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    region: Mapped[str | None] = mapped_column(String(32), nullable=True)
    root_exercise_id: Mapped[int | None] = mapped_column(
        ForeignKey("exercise_list.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    image_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    gif_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    external_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    media_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attribution: Mapped[str | None] = mapped_column(String(255), nullable=True)
    catalog_tier: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="extended",
        server_default="extended",
    )
    name_i18n: Mapped[dict[str, str] | None] = mapped_column(_JSONB, nullable=True)
    aliases: Mapped[list[str] | None] = mapped_column(_JSONB, nullable=True)
    instructions: Mapped[dict[str, str] | None] = mapped_column(_JSONB, nullable=True)
    instruction_steps: Mapped[dict[str, list[str]] | None] = mapped_column(_JSONB, nullable=True)
    search_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_exercise_list_name_gin", "name", postgresql_ops={"name": "gin_trgm_ops"}),
        Index("ix_muscle_group_btree", "muscle_group"),
        Index("ix_equipment_btree", "equipment"),
        Index("ix_exercise_list_catalog_tier", "catalog_tier"),
        Index("ix_exercise_list_equipment_detail", "equipment_detail"),
        Index("ix_exercise_list_movement_type", "movement_type"),
        Index("ix_exercise_list_region", "region"),
        Index(
            "uq_exercise_list_external_source_id",
            "external_source",
            "external_id",
            unique=True,
            postgresql_where=text("external_source IS NOT NULL AND external_id IS NOT NULL"),
            sqlite_where=text("external_source IS NOT NULL AND external_id IS NOT NULL"),
        ),
        Index(
            "ix_exercise_list_search_text_gin",
            "search_text",
            postgresql_using="gin",
            postgresql_ops={"search_text": "gin_trgm_ops"},
        ),
    )

    root_exercise: Mapped[ExerciseList | None] = relationship(
        "ExerciseList",
        remote_side=[id],
        foreign_keys=[root_exercise_id],
        back_populates="variants",
    )

    variants: Mapped[list[ExerciseList]] = relationship(
        "ExerciseList",
        foreign_keys=[root_exercise_id],
        back_populates="root_exercise",
    )

    def __repr__(self) -> str:
        return f"<ExerciseList(id={self.id}, name='{self.name}')>"
