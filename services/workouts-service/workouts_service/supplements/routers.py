from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from ..dependencies import get_current_user_id
from . import models as supplements_models
from .schemas import (
    Food,
    FoodResponse,
    Medication,
    MedicationResponse,
    NutritionOverviewResponse,
    NutritionTargetResponse,
    NutritionTargetUpsert,
    SessionData,
    SessionDataResponse,
    Supplement,
    SupplementResponse,
)
from .services import (
    create_food,
    create_medication,
    create_session,
    create_supplement,
    delete_food,
    delete_medication,
    delete_session,
    delete_supplement,
    get_all_food,
    get_all_medications,
    get_all_supplements,
    get_food,
    get_medication,
    get_nutrition_overview,
    get_nutrition_target,
    get_session,
    get_session_by_applied_plan_workout_id,
    get_session_by_workout_id,
    get_sessions_by_user_id,
    get_supplement,
    update_food,
    update_medication,
    update_session,
    update_supplement,
    upsert_nutrition_target,
)

supplements_router = APIRouter(prefix="/supplements")


def get_db():
    session_factory = supplements_models.get_supplements_session_factory()
    if session_factory is None:
        reason = supplements_models.get_db_unavailable_reason()
        detail = "Supplements database is unavailable (PostgreSQL required)"
        if reason:
            detail = f"{detail}: {reason}"
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=detail,
        )
    db = session_factory()
    try:
        yield db
    except OperationalError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supplements database is unavailable (PostgreSQL connection failed)",
        ) from exc
    finally:
        db.close()


def _to_session_response(session: supplements_models.SessionDataModel) -> SessionDataResponse:
    return SessionDataResponse(
        id=session.id,
        user_id=session.user_id,
        session_id=session.session_id,
        entries=session.entries,
        workout_id=session.workout_id,
        applied_plan_workout_id=session.applied_plan_workout_id,
        date=session.date.isoformat(),
    )


@supplements_router.post("/food", response_model=FoodResponse, status_code=status.HTTP_201_CREATED)
def create_food_endpoint(
    payload: Food,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    del current_user_id
    food = create_food(db, payload)
    return FoodResponse(
        id=food.id,
        name=food.name,
        unit=food.unit,
        dosage=food.dosage,
        calories=food.calories,
        proteins=food.proteins,
        fats=food.fats,
        carbs=food.carbs,
        weight_g=food.weight_g,
        created_at=food.created_at.isoformat(),
    )


@supplements_router.get("/food/{food_id}", response_model=FoodResponse)
def get_food_endpoint(food_id: int, db: Session = Depends(get_db)):
    food = get_food(db, food_id)
    if not food:
        raise HTTPException(status_code=404, detail="Food not found")
    return FoodResponse(
        id=food.id,
        name=food.name,
        unit=food.unit,
        dosage=food.dosage,
        calories=food.calories,
        proteins=food.proteins,
        fats=food.fats,
        carbs=food.carbs,
        weight_g=food.weight_g,
        created_at=food.created_at.isoformat(),
    )


@supplements_router.get("/food", response_model=list[FoodResponse])
def get_all_food_endpoint(db: Session = Depends(get_db)):
    foods = get_all_food(db)
    return [
        FoodResponse(
            id=f.id,
            name=f.name,
            unit=f.unit,
            dosage=f.dosage,
            calories=f.calories,
            proteins=f.proteins,
            fats=f.fats,
            carbs=f.carbs,
            weight_g=f.weight_g,
            created_at=f.created_at.isoformat(),
        )
        for f in foods
    ]


@supplements_router.put("/food/{food_id}", response_model=FoodResponse)
def update_food_endpoint(
    food_id: int,
    payload: Food,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    del current_user_id
    food = update_food(db, food_id, payload)
    if not food:
        raise HTTPException(status_code=404, detail="Food not found")
    return FoodResponse(
        id=food.id,
        name=food.name,
        unit=food.unit,
        dosage=food.dosage,
        calories=food.calories,
        proteins=food.proteins,
        fats=food.fats,
        carbs=food.carbs,
        weight_g=food.weight_g,
        created_at=food.created_at.isoformat(),
    )


@supplements_router.delete("/food/{food_id}")
def delete_food_endpoint(
    food_id: int,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    del current_user_id
    result = delete_food(db, food_id)
    if not result:
        raise HTTPException(status_code=404, detail="Food not found")
    return {"deleted": True}


@supplements_router.post("/supplement", response_model=SupplementResponse, status_code=status.HTTP_201_CREATED)
def create_supplement_endpoint(
    payload: Supplement,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    del current_user_id
    supplement = create_supplement(db, payload)
    return SupplementResponse(
        id=supplement.id,
        name=supplement.name,
        unit=supplement.unit,
        dosage=supplement.dosage,
        created_at=supplement.created_at.isoformat(),
    )


@supplements_router.get("/supplement/{supplement_id}", response_model=SupplementResponse)
def get_supplement_endpoint(supplement_id: int, db: Session = Depends(get_db)):
    supplement = get_supplement(db, supplement_id)
    if not supplement:
        raise HTTPException(status_code=404, detail="Supplement not found")
    return SupplementResponse(
        id=supplement.id,
        name=supplement.name,
        unit=supplement.unit,
        dosage=supplement.dosage,
        created_at=supplement.created_at.isoformat(),
    )


@supplements_router.get("/supplement", response_model=list[SupplementResponse])
def get_all_supplements_endpoint(db: Session = Depends(get_db)):
    supplements = get_all_supplements(db)
    return [
        SupplementResponse(
            id=s.id,
            name=s.name,
            unit=s.unit,
            dosage=s.dosage,
            created_at=s.created_at.isoformat(),
        )
        for s in supplements
    ]


@supplements_router.put("/supplement/{supplement_id}", response_model=SupplementResponse)
def update_supplement_endpoint(
    supplement_id: int,
    payload: Supplement,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    del current_user_id
    supplement = update_supplement(db, supplement_id, payload)
    if not supplement:
        raise HTTPException(status_code=404, detail="Supplement not found")
    return SupplementResponse(
        id=supplement.id,
        name=supplement.name,
        unit=supplement.unit,
        dosage=supplement.dosage,
        created_at=supplement.created_at.isoformat(),
    )


@supplements_router.delete("/supplement/{supplement_id}")
def delete_supplement_endpoint(
    supplement_id: int,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    del current_user_id
    result = delete_supplement(db, supplement_id)
    if not result:
        raise HTTPException(status_code=404, detail="Supplement not found")
    return {"deleted": True}


@supplements_router.post("/medication", response_model=MedicationResponse, status_code=status.HTTP_201_CREATED)
def create_medication_endpoint(
    payload: Medication,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    del current_user_id
    medication = create_medication(db, payload)
    return MedicationResponse(
        id=medication.id,
        name=medication.name,
        unit=medication.unit,
        dosage=medication.dosage,
        half_life_hours=medication.half_life_hours,
        concentration=medication.concentration,
        created_at=medication.created_at.isoformat(),
    )


@supplements_router.get("/medication/{medication_id}", response_model=MedicationResponse)
def get_medication_endpoint(medication_id: int, db: Session = Depends(get_db)):
    medication = get_medication(db, medication_id)
    if not medication:
        raise HTTPException(status_code=404, detail="Medication not found")
    return MedicationResponse(
        id=medication.id,
        name=medication.name,
        unit=medication.unit,
        dosage=medication.dosage,
        half_life_hours=medication.half_life_hours,
        concentration=medication.concentration,
        created_at=medication.created_at.isoformat(),
    )


@supplements_router.get("/medication", response_model=list[MedicationResponse])
def get_all_medications_endpoint(db: Session = Depends(get_db)):
    medications = get_all_medications(db)
    return [
        MedicationResponse(
            id=m.id,
            name=m.name,
            unit=m.unit,
            dosage=m.dosage,
            half_life_hours=m.half_life_hours,
            concentration=m.concentration,
            created_at=m.created_at.isoformat(),
        )
        for m in medications
    ]


@supplements_router.put("/medication/{medication_id}", response_model=MedicationResponse)
def update_medication_endpoint(
    medication_id: int,
    payload: Medication,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    del current_user_id
    medication = update_medication(db, medication_id, payload)
    if not medication:
        raise HTTPException(status_code=404, detail="Medication not found")
    return MedicationResponse(
        id=medication.id,
        name=medication.name,
        unit=medication.unit,
        dosage=medication.dosage,
        half_life_hours=medication.half_life_hours,
        concentration=medication.concentration,
        created_at=medication.created_at.isoformat(),
    )


@supplements_router.delete("/medication/{medication_id}")
def delete_medication_endpoint(
    medication_id: int,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    del current_user_id
    result = delete_medication(db, medication_id)
    if not result:
        raise HTTPException(status_code=404, detail="Medication not found")
    return {"deleted": True}


@supplements_router.post("/session", response_model=SessionDataResponse, status_code=status.HTTP_201_CREATED)
def create_session_endpoint(
    payload: SessionData,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    session = create_session(db, payload, user_id=current_user_id)
    return _to_session_response(session)


@supplements_router.get("/session/{session_id}", response_model=SessionDataResponse)
def get_session_endpoint(
    session_id: str,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    session = get_session(db, session_id, user_id=current_user_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return _to_session_response(session)


@supplements_router.get("/session", response_model=list[SessionDataResponse])
def get_all_sessions_endpoint(
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    sessions = get_sessions_by_user_id(db, current_user_id)
    return [_to_session_response(s) for s in sessions]


@supplements_router.get("/session/user/{user_id}", response_model=list[SessionDataResponse])
def get_sessions_by_user_id_endpoint(
    user_id: str,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    if user_id != current_user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    sessions = get_sessions_by_user_id(db, current_user_id)
    return [_to_session_response(s) for s in sessions]


@supplements_router.get("/session/workout/{workout_id}", response_model=SessionDataResponse)
def get_session_by_workout_id_endpoint(
    workout_id: int,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    session = get_session_by_workout_id(db, workout_id, user_id=current_user_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return _to_session_response(session)


@supplements_router.get("/session/applied-plan-workout/{applied_plan_workout_id}", response_model=SessionDataResponse)
def get_session_by_applied_plan_workout_id_endpoint(
    applied_plan_workout_id: int,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    session = get_session_by_applied_plan_workout_id(
        db,
        applied_plan_workout_id,
        user_id=current_user_id,
    )
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return _to_session_response(session)


@supplements_router.put("/session/{session_id}", response_model=SessionDataResponse)
def update_session_endpoint(
    session_id: str,
    payload: SessionData,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    session = update_session(db, session_id, payload, user_id=current_user_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return _to_session_response(session)


def _to_target_response(target: supplements_models.NutritionTargetModel) -> NutritionTargetResponse:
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


@supplements_router.get("/target", response_model=NutritionTargetResponse | None)
def get_nutrition_target_endpoint(
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    target = get_nutrition_target(db, user_id=current_user_id)
    if not target:
        return None
    return _to_target_response(target)


@supplements_router.put("/target", response_model=NutritionTargetResponse)
def upsert_nutrition_target_endpoint(
    payload: NutritionTargetUpsert,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    target = upsert_nutrition_target(db, payload, user_id=current_user_id)
    return _to_target_response(target)


@supplements_router.get("/overview", response_model=NutritionOverviewResponse)
def get_nutrition_overview_endpoint(
    date: str | None = Query(default=None, description="Target date in YYYY-MM-DD format (defaults to today UTC)"),
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    parsed_date = None
    if date is not None:
        try:
            parsed_date = datetime.strptime(date, "%Y-%m-%d").date()
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Invalid date format; expected YYYY-MM-DD",
            ) from exc
    return get_nutrition_overview(db, user_id=current_user_id, target_date=parsed_date)


@supplements_router.delete("/session/{session_id}")
def delete_session_endpoint(
    session_id: str,
    db: Session = Depends(get_db),
    current_user_id: str = Depends(get_current_user_id),
):
    result = delete_session(db, session_id, user_id=current_user_id)
    if not result:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"deleted": True}
