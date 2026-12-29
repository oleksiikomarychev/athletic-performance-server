from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class EffortType(StrEnum):
    RPE = "RPE"
    RIR = "RIR"


class MovementType(StrEnum):
    compound = "compound"
    isolation = "isolation"


class Region(StrEnum):
    upper = "upper"
    lower = "lower"


class CatalogTier(StrEnum):
    core = "core"
    extended = "extended"
    custom = "custom"


class MuscleInfo(BaseModel):
    key: str
    label: str
    group: str


class ExerciseListSummaryBase(BaseModel):
    name: str = Field(..., max_length=255)
    muscle_group: str | None = None
    equipment: str | None = None
    equipment_detail: str | None = Field(
        None,
        max_length=64,
        description="Detailed equipment subtype in snake_case",
    )
    target_muscles: list[str] | None = Field(None, description="Primary target muscles")
    synergist_muscles: list[str] | None = Field(None, description="Synergist muscles involved")
    movement_type: MovementType | None = Field(None, description="compound or isolation")
    region: Region | None = Field(None, description="upper or lower")
    root_exercise_id: int | None = Field(
        None,
        description="ID of the root/base exercise definition this exercise is a variant of",
    )
    catalog_tier: CatalogTier | None = Field(
        None,
        description="Catalog tier: core, extended, or custom",
    )
    external_source: str | None = Field(None, max_length=64, description="External dataset source")
    external_id: str | None = Field(None, max_length=64, description="Identifier in external dataset")
    media_id: str | None = Field(None, max_length=64, description="Source media identifier")
    attribution: str | None = Field(None, max_length=255, description="Media/content attribution notice")
    name_i18n: dict[str, str] | None = Field(
        None,
        description="Localized exercise names by language code (e.g. en, uk)",
    )
    aliases: list[str] | None = Field(None, description="Alternative names and search aliases")

    image_url: str | None = Field(None, description="URL to exercise image (png/jpg)")
    gif_url: str | None = Field(None, description="URL to exercise gif animation")


class ExerciseListBase(ExerciseListSummaryBase):
    instructions: dict[str, str] | None = Field(
        None,
        description="Localized exercise instructions by language code",
    )
    instruction_steps: dict[str, list[str]] | None = Field(
        None,
        description="Localized step-by-step instructions by language code",
    )


class ExerciseListCreate(ExerciseListBase):
    catalog_tier: CatalogTier = Field(
        CatalogTier.custom,
        description="Catalog tier: core, extended, or custom",
    )

    @field_validator("catalog_tier", mode="before")
    @classmethod
    def _default_catalog_tier(cls, value: CatalogTier | str | None) -> CatalogTier | str:
        if value is None:
            return CatalogTier.custom
        return value


class ExerciseListSummaryResponse(ExerciseListSummaryBase):
    id: int
    catalog_tier: CatalogTier = Field(
        CatalogTier.extended,
        description="Catalog tier: core, extended, or custom",
    )

    model_config = ConfigDict(from_attributes=True, str_strip_whitespace=True)

    @field_validator("catalog_tier", mode="before")
    @classmethod
    def _default_catalog_tier(cls, value: CatalogTier | str | None) -> CatalogTier | str:
        if value is None:
            return CatalogTier.extended
        return value


class ExerciseListResponse(ExerciseListBase):
    id: int
    catalog_tier: CatalogTier = Field(
        CatalogTier.extended,
        description="Catalog tier: core, extended, or custom",
    )

    model_config = ConfigDict(from_attributes=True, str_strip_whitespace=True)

    @field_validator("catalog_tier", mode="before")
    @classmethod
    def _default_catalog_tier(cls, value: CatalogTier | str | None) -> CatalogTier | str:
        if value is None:
            return CatalogTier.extended
        return value
