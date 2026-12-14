from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from .models import FoodModel, MedicationModel, NutritionTargetModel, SessionDataModel, SupplementModel
from .schemas import (
    BaseEntry,
    Food,
    Medication,
    NutritionDailyTotals,
    NutritionOverviewResponse,
    NutritionTargetResponse,
    NutritionTargetUpsert,
    SessionData,
    SessionDataResponse,
    Supplement,
)


def _to_dict(payload: Any, *, mode: str = "python") -> dict[str, Any]:
    if hasattr(payload, "model_dump"):
        return payload.model_dump(mode=mode)
    return payload.dict()


def _serialize_entries(entries: list[BaseEntry]) -> list[dict[str, Any]]:
    return [_to_dict(entry, mode="json") for entry in entries]


def create_food(db: Session, payload: Food) -> FoodModel:
    food = FoodModel(**_to_dict(payload))
    db.add(food)
    db.commit()
    db.refresh(food)
    return food


def get_food(db: Session, food_id: int) -> FoodModel | None:
    return db.query(FoodModel).filter(FoodModel.id == food_id).first()


def get_all_food(db: Session) -> list[FoodModel]:
    return db.query(FoodModel).all()


def update_food(db: Session, food_id: int, payload: Food) -> FoodModel | None:
    food = db.query(FoodModel).filter(FoodModel.id == food_id).first()
    if food:
        for key, value in _to_dict(payload).items():
            setattr(food, key, value)
        db.commit()
        db.refresh(food)
    return food


def delete_food(db: Session, food_id: int) -> bool:
    food = db.query(FoodModel).filter(FoodModel.id == food_id).first()
    if food:
        db.delete(food)
        db.commit()
        return True
    return False


def create_supplement(db: Session, payload: Supplement) -> SupplementModel:
    supplement = SupplementModel(**_to_dict(payload))
    db.add(supplement)
    db.commit()
    db.refresh(supplement)
    return supplement


def get_supplement(db: Session, supplement_id: int) -> SupplementModel | None:
    return db.query(SupplementModel).filter(SupplementModel.id == supplement_id).first()


def get_all_supplements(db: Session) -> list[SupplementModel]:
    return db.query(SupplementModel).all()


def update_supplement(db: Session, supplement_id: int, payload: Supplement) -> SupplementModel | None:
    supplement = db.query(SupplementModel).filter(SupplementModel.id == supplement_id).first()
    if supplement:
        for key, value in _to_dict(payload).items():
            setattr(supplement, key, value)
        db.commit()
        db.refresh(supplement)
    return supplement


def delete_supplement(db: Session, supplement_id: int) -> bool:
    supplement = db.query(SupplementModel).filter(SupplementModel.id == supplement_id).first()
    if supplement:
        db.delete(supplement)
        db.commit()
        return True
    return False


def create_medication(db: Session, payload: Medication) -> MedicationModel:
    medication = MedicationModel(**_to_dict(payload))
    db.add(medication)
    db.commit()
    db.refresh(medication)
    return medication


def get_medication(db: Session, medication_id: int) -> MedicationModel | None:
    return db.query(MedicationModel).filter(MedicationModel.id == medication_id).first()


def get_all_medications(db: Session) -> list[MedicationModel]:
    return db.query(MedicationModel).all()


def update_medication(db: Session, medication_id: int, payload: Medication) -> MedicationModel | None:
    medication = db.query(MedicationModel).filter(MedicationModel.id == medication_id).first()
    if medication:
        for key, value in _to_dict(payload).items():
            setattr(medication, key, value)
        db.commit()
        db.refresh(medication)
    return medication


def delete_medication(db: Session, medication_id: int) -> bool:
    medication = db.query(MedicationModel).filter(MedicationModel.id == medication_id).first()
    if medication:
        db.delete(medication)
        db.commit()
        return True
    return False


def create_session(db: Session, payload: SessionData, *, user_id: str) -> SessionDataModel:
    session = SessionDataModel(
        user_id=user_id,
        session_id=payload.session_id,
        entries=_serialize_entries(payload.entries),
        workout_id=payload.workout_id,
        applied_plan_workout_id=payload.applied_plan_workout_id,
        date=payload.date,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


def get_session(db: Session, session_id: str, *, user_id: str) -> SessionDataModel | None:
    return (
        db.query(SessionDataModel)
        .filter(
            SessionDataModel.session_id == session_id,
            SessionDataModel.user_id == user_id,
        )
        .first()
    )


def get_session_by_user_id(db: Session, user_id: str) -> SessionDataModel | None:
    return db.query(SessionDataModel).filter(SessionDataModel.user_id == user_id).first()


def get_session_by_workout_id(db: Session, workout_id: int, *, user_id: str) -> SessionDataModel | None:
    return (
        db.query(SessionDataModel)
        .filter(
            SessionDataModel.workout_id == workout_id,
            SessionDataModel.user_id == user_id,
        )
        .first()
    )


def get_session_by_applied_plan_workout_id(
    db: Session,
    applied_plan_workout_id: int,
    *,
    user_id: str,
) -> SessionDataModel | None:
    return (
        db.query(SessionDataModel)
        .filter(
            SessionDataModel.applied_plan_workout_id == applied_plan_workout_id,
            SessionDataModel.user_id == user_id,
        )
        .first()
    )


def get_sessions_by_user_id(db: Session, user_id: str) -> list[SessionDataModel]:
    return db.query(SessionDataModel).filter(SessionDataModel.user_id == user_id).all()


def update_session(
    db: Session,
    session_id: str,
    payload: SessionData,
    *,
    user_id: str,
) -> SessionDataModel | None:
    session = (
        db.query(SessionDataModel)
        .filter(
            SessionDataModel.session_id == session_id,
            SessionDataModel.user_id == user_id,
        )
        .first()
    )
    if session:
        session.entries = _serialize_entries(payload.entries)
        session.workout_id = payload.workout_id
        session.applied_plan_workout_id = payload.applied_plan_workout_id
        session.date = payload.date
        db.commit()
        db.refresh(session)
    return session


def delete_session(db: Session, session_id: str, *, user_id: str) -> bool:
    session = (
        db.query(SessionDataModel)
        .filter(
            SessionDataModel.session_id == session_id,
            SessionDataModel.user_id == user_id,
        )
        .first()
    )
    if session:
        db.delete(session)
        db.commit()
        return True
    return False


def _utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _extract_non_negative_float(entry: dict[str, Any], *keys: str) -> float:
    for key in keys:
        raw = entry.get(key)
        if raw is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        return max(0.0, value)
    return 0.0


def _to_target_response(target: NutritionTargetModel) -> NutritionTargetResponse:
    return NutritionTargetResponse(
        id=target.id,
        user_id=target.user_id,
        daily_calories=target.daily_calories,
        daily_proteins_g=target.daily_proteins_g,
        daily_fats_g=target.daily_fats_g,
        daily_carbs_g=target.daily_carbs_g,
        source_plan_id=target.source_plan_id,
        notes=target.notes,
        updated_at=target.updated_at.isoformat(),
    )


def _to_session_response(session: SessionDataModel) -> SessionDataResponse:
    return SessionDataResponse(
        id=session.id,
        user_id=session.user_id,
        session_id=session.session_id,
        entries=session.entries,
        workout_id=session.workout_id,
        applied_plan_workout_id=session.applied_plan_workout_id,
        date=session.date.isoformat(),
    )


def get_nutrition_target(db: Session, *, user_id: str) -> NutritionTargetModel | None:
    return db.query(NutritionTargetModel).filter(NutritionTargetModel.user_id == user_id).first()


def upsert_nutrition_target(
    db: Session,
    payload: NutritionTargetUpsert,
    *,
    user_id: str,
) -> NutritionTargetModel:
    target = get_nutrition_target(db, user_id=user_id)
    now = _utc_now_naive()
    if target is None:
        target = NutritionTargetModel(
            user_id=user_id,
            daily_calories=payload.daily_calories,
            daily_proteins_g=payload.daily_proteins_g,
            daily_fats_g=payload.daily_fats_g,
            daily_carbs_g=payload.daily_carbs_g,
            source_plan_id=payload.source_plan_id,
            notes=payload.notes,
            updated_at=now,
        )
        db.add(target)
    else:
        target.daily_calories = payload.daily_calories
        target.daily_proteins_g = payload.daily_proteins_g
        target.daily_fats_g = payload.daily_fats_g
        target.daily_carbs_g = payload.daily_carbs_g
        target.source_plan_id = payload.source_plan_id
        target.notes = payload.notes
        target.updated_at = now
    db.commit()
    db.refresh(target)
    return target


def get_nutrition_overview(
    db: Session,
    *,
    user_id: str,
    target_date: date | None = None,
) -> NutritionOverviewResponse:
    resolved_date = target_date or datetime.now(UTC).date()
    start_dt = datetime(resolved_date.year, resolved_date.month, resolved_date.day)
    end_dt = start_dt + timedelta(days=1)

    sessions = (
        db.query(SessionDataModel)
        .filter(
            SessionDataModel.user_id == user_id,
            SessionDataModel.date >= start_dt,
            SessionDataModel.date < end_dt,
        )
        .order_by(SessionDataModel.date.asc(), SessionDataModel.id.asc())
        .all()
    )

    total_calories = 0.0
    total_proteins = 0.0
    total_fats = 0.0
    total_carbs = 0.0
    entries_count = 0

    for session in sessions:
        raw_entries = session.entries if isinstance(session.entries, list) else []
        for item in raw_entries:
            if not isinstance(item, dict):
                continue
            entries_count += 1
            total_calories += _extract_non_negative_float(item, "calories", "kcal")
            total_proteins += _extract_non_negative_float(item, "proteins", "protein", "proteins_g", "protein_g")
            total_fats += _extract_non_negative_float(item, "fats", "fat", "fats_g", "fat_g")
            total_carbs += _extract_non_negative_float(item, "carbs", "carbohydrates", "carbs_g")

    actual_totals = NutritionDailyTotals(
        calories=round(total_calories, 2),
        proteins_g=round(total_proteins, 2),
        fats_g=round(total_fats, 2),
        carbs_g=round(total_carbs, 2),
        entries_count=entries_count,
    )

    target = get_nutrition_target(db, user_id=user_id)
    target_response = _to_target_response(target) if target is not None else None
    remaining: NutritionDailyTotals | None = None
    if target is not None:
        remaining = NutritionDailyTotals(
            calories=round(target.daily_calories - actual_totals.calories, 2),
            proteins_g=round(target.daily_proteins_g - actual_totals.proteins_g, 2),
            fats_g=round(target.daily_fats_g - actual_totals.fats_g, 2),
            carbs_g=round(target.daily_carbs_g - actual_totals.carbs_g, 2),
            entries_count=0,
        )

    return NutritionOverviewResponse(
        date=resolved_date.isoformat(),
        target=target_response,
        actual_totals=actual_totals,
        remaining=remaining,
        sessions=[_to_session_response(s) for s in sessions],
    )
