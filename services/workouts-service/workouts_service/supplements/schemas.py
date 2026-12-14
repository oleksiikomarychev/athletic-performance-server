from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class UnitType(str, Enum):
    GRAM = "g"
    MILLIGRAM = "mg"
    MICROGRAM = "mcg"
    KCAL = "kcal"
    MILLILITER = "ml"
    IU = "IU"
    UNIT = "U"


class BaseEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    unit: UnitType
    dosage: float = Field(..., gt=0)


class Food(BaseEntry):
    model_config = ConfigDict(extra="ignore")

    calories: float = 0
    proteins: float = 0
    fats: float = 0
    carbs: float = 0
    weight_g: float = Field(..., gt=0)


class Supplement(BaseEntry):
    model_config = ConfigDict(extra="ignore")


class Medication(BaseEntry):
    model_config = ConfigDict(extra="ignore")

    half_life_hours: float | None = None

    concentration: float | None = Field(None, description="Количество вещества на 1 мл или 1 единицу")

    @property
    def total_active_substance(self) -> float:
        if self.concentration:
            return self.dosage * self.concentration
        return self.dosage


class SessionData(BaseModel):
    id: int | None = None
    user_id: str | None = None
    session_id: str
    entries: list[BaseEntry]
    workout_id: int | None = None
    applied_plan_workout_id: int | None = None
    date: datetime


class FoodResponse(BaseModel):
    id: int
    name: str
    unit: UnitType
    dosage: float
    calories: float
    proteins: float
    fats: float
    carbs: float
    weight_g: float
    created_at: str


class SupplementResponse(BaseModel):
    id: int
    name: str
    unit: UnitType
    dosage: float
    created_at: str


class MedicationResponse(BaseModel):
    id: int
    name: str
    unit: UnitType
    dosage: float
    half_life_hours: float | None
    concentration: float | None
    created_at: str


class SessionDataResponse(BaseModel):
    id: int
    user_id: str
    session_id: str
    entries: list[BaseEntry]
    workout_id: int | None
    applied_plan_workout_id: int | None
    date: str


class NutritionTargetUpsert(BaseModel):
    daily_calories: float = Field(0.0, ge=0)
    daily_proteins_g: float = Field(0.0, ge=0)
    daily_fats_g: float = Field(0.0, ge=0)
    daily_carbs_g: float = Field(0.0, ge=0)
    source_plan_id: int | None = None
    notes: str | None = None


class NutritionTargetResponse(BaseModel):
    id: int
    user_id: str
    daily_calories: float
    daily_proteins_g: float
    daily_fats_g: float
    daily_carbs_g: float
    source_plan_id: int | None
    notes: str | None
    updated_at: str


class NutritionDailyTotals(BaseModel):
    calories: float = 0.0
    proteins_g: float = 0.0
    fats_g: float = 0.0
    carbs_g: float = 0.0
    entries_count: int = 0


class NutritionOverviewResponse(BaseModel):
    date: str
    target: NutritionTargetResponse | None = None
    actual_totals: NutritionDailyTotals
    remaining: NutritionDailyTotals | None = None
    sessions: list[SessionDataResponse]
