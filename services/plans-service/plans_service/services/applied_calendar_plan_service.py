import asyncio
import contextlib
import math
import os
import re
import urllib.parse
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import structlog
from fastapi import HTTPException
from sqlalchemy import or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend_common.http_client import ServiceClient

from .. import workout_calculation
from ..models.calendar import (
    AppliedCalendarPlan,
    CalendarPlan,
    Mesocycle,
    Microcycle,
    PlanAdopter,
    PlanExercise,
    PlanWorkout,
)
from ..rpc import get_effort, get_intensity, get_volume
from ..schemas.calendar_plan import (
    AppliedCalendarPlanResponse,
    ApplyPlanComputeSettings,
    CalendarPlanResponse,
    RoundingMode,
    UserMaxResponse,
)
from ..schemas.mesocycle import MesocycleResponse, MicrocycleResponse
from .calendar_plan_service import CalendarPlanService
from .template_service import TemplateService

logger = structlog.get_logger(__name__)


def _parse_optional_timeout_seconds(value: str | None, default: float) -> float | None:
    raw = (value or "").strip()
    if not raw:
        return default
    try:
        parsed = float(raw)
    except ValueError:
        return default
    if parsed <= 0:
        return None
    return parsed


class AppliedCalendarPlanService:
    def __init__(self, db: AsyncSession, user_id: str):
        self.db = db
        self.user_id = user_id

    def _require_user_id(self) -> str:
        if not self.user_id:
            raise ValueError("User context required")
        return self.user_id

    def _auth_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
        }
        user_id = self.user_id
        if user_id:
            headers["X-User-Id"] = user_id
        return headers

    async def _lock_and_check_active_plan(self, *, replace_active: bool) -> None:
        user_id = self._require_user_id()
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:user_id), 0)"),
            {"user_id": user_id},
        )

        active_result = await self.db.execute(
            select(AppliedCalendarPlan.id).where(
                AppliedCalendarPlan.user_id == user_id,
                AppliedCalendarPlan.is_active.is_(True),
            )
        )
        if active_result.scalar_one_or_none() is not None and not replace_active:
            raise HTTPException(status_code=409, detail="An active plan already exists")

    async def _cleanup_failed_application(self, applied_plan_id: int) -> None:
        secret = (os.getenv("INTERNAL_GATEWAY_SECRET") or "").strip()
        if not secret:
            raise RuntimeError("INTERNAL_GATEWAY_SECRET is required for workout cleanup")
        base = (os.getenv("WORKOUTS_SERVICE_URL") or "http://workouts-service:8004").rstrip("/")
        url = f"{base}/internal/users/{self._require_user_id()}/applied-plans/{applied_plan_id}/cleanup"
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(url, headers={"X-Internal-Secret": secret})
            response.raise_for_status()

    async def _fetch_user_maxes(self, exercise_ids: list[int]) -> list[dict]:
        if not exercise_ids:
            return []
        user_max_base = (os.getenv("USER_MAX_SERVICE_URL") or "http://user-max-service:8003").rstrip("/")
        base = f"{user_max_base}/user-max"
        headers = self._auth_headers()

        async def fetch_one(ex_id, client):
            try:
                url = f"{base}/by_exercise/{ex_id}"
                response = await client.get(url, headers=headers)
                response.raise_for_status()
                data = response.json()
                if isinstance(data, list):
                    return data
                else:
                    return []
            except (httpx.RequestError, ValueError):
                return []

        async with httpx.AsyncClient(timeout=10.0) as client:
            tasks = [fetch_one(ex_id, client) for ex_id in exercise_ids]
            results = await asyncio.gather(*tasks)

            user_maxes = [max for sublist in results for max in sublist]
            return user_maxes

    async def _fetch_user_maxes_by_ids(self, user_max_ids: list[int]) -> list[dict]:
        if not user_max_ids:
            return []
        headers = self._auth_headers()
        base = (os.getenv("USER_MAX_SERVICE_URL") or "http://user-max-service:8003").rstrip("/")

        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                url = f"{base}/user-max/by-ids"
                params = {"ids": user_max_ids}
                response = await client.get(url, params=params, headers=headers)
                response.raise_for_status()
                data = response.json()
                if isinstance(data, list):
                    return data
            except (httpx.RequestError, ValueError):
                logger.warning("_fetch_user_maxes_by_ids_failed", user_max_ids=user_max_ids, exc_info=True)
        return []

    async def _ensure_exercises_present(self, exercise_ids: set[int]) -> None:
        if not exercise_ids:
            return

        base = os.getenv("EXERCISES_SERVICE_URL", "http://exercises-service:8002")
        headers = self._auth_headers()

        async with httpx.AsyncClient(timeout=10.0) as client:
            for ex_id in exercise_ids:
                try:
                    url = f"{base.rstrip('/')}/exercises/definitions/{ex_id}"
                    response = await client.get(url, headers=headers)
                    if response.status_code == 200:
                        continue
                except httpx.RequestError:
                    continue
        return

    async def _fetch_exercise_metadata(self, exercise_ids: set[int]) -> dict[int, dict[str, Any]]:
        if not exercise_ids:
            return {}

        base = os.getenv("EXERCISES_SERVICE_URL", "http://exercises-service:8002")
        headers = self._auth_headers()
        params = {"ids": ",".join(str(eid) for eid in sorted(exercise_ids))}
        url = f"{base.rstrip('/')}/exercises/definitions/"

        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                response = await client.get(url, params=params, headers=headers)
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, list):
                    return {}
                meta: dict[int, dict[str, Any]] = {}
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    try:
                        ex_id = int(item.get("id"))
                    except (TypeError, ValueError):
                        continue
                    meta[ex_id] = item
                return meta
        except (httpx.HTTPError, ValueError):
            logger.warning("_fetch_exercise_metadata_failed", exercise_ids=list(exercise_ids), exc_info=True)
            return {}

    def _build_exercise_scope(self, exercise_meta: dict[int, dict[str, Any]]) -> dict[str, dict[str, set[int]]]:
        from collections import defaultdict

        by_group: dict[str, set[int]] = defaultdict(set)
        by_target: dict[str, set[int]] = defaultdict(set)

        for ex_id, meta in (exercise_meta or {}).items():
            muscle_group = (meta.get("muscle_group") or "").strip().lower()
            if muscle_group:
                by_group[muscle_group].add(ex_id)
            for tm in meta.get("target_muscles") or []:
                key = (tm or "").strip().lower()
                if key:
                    by_target[key].add(ex_id)

        return {
            "by_muscle_group": {k: set(v) for k, v in by_group.items()},
            "by_target_muscle": {k: set(v) for k, v in by_target.items()},
        }

    @staticmethod
    def _macro_weight_settings(exercises, maxima, compute):
        exercise_ids = {ex["exercise_id"] for ex in exercises}
        return {
            "effective_maxima": {
                str(eid): maxima[eid] for eid in exercise_ids if compute.compute_weights and eid in maxima
            },
            "rounding_step": compute.rounding_step,
            "rounding_mode": compute.rounding_mode.value,
        }

    async def _generate_workouts_via_rpc(
        self, applied_plan_id: int, workouts: list[dict[str, Any]], compute: ApplyPlanComputeSettings
    ) -> list[int] | None:
        import traceback

        logger.info(
            "generate_workouts_via_rpc_entry",
            applied_plan_id=applied_plan_id,
            workout_count=len(workouts),
            compute_weights=compute.compute_weights,
            caller_stack=traceback.format_stack()[-3].strip() if traceback.format_stack() else "unknown",
        )

        bases = [os.getenv("WORKOUTS_SERVICE_URL", "http://workouts-service:8004")]
        headers = self._auth_headers()

        logger.info(
            "apply_plan_generate_workouts",
            applied_plan_id=applied_plan_id,
            workout_count=len(workouts),
        )

        timeout_seconds = _parse_optional_timeout_seconds(
            os.getenv("WORKOUT_GENERATION_TIMEOUT_SECONDS"),
            300.0,
        )

        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            for base in bases:
                paths = ["workouts/workout-generation/generate"]
                for path in paths:
                    url = urllib.parse.urljoin(base, path)
                    try:
                        logger.info("apply_plan_rpc_post", url=url)
                        response = await client.post(
                            url,
                            json={
                                "applied_plan_id": applied_plan_id,
                                "compute_weights": compute.compute_weights,
                                "rounding_step": compute.rounding_step,
                                "rounding_mode": compute.rounding_mode,
                                "workouts": workouts,
                            },
                            headers=headers,
                        )
                        response.raise_for_status()
                        body = response.json()
                        workout_ids = body.get("workout_ids") if isinstance(body, dict) else None
                        if (
                            not isinstance(workout_ids, list)
                            or len(workout_ids) != len(workouts)
                            or any(type(workout_id) is not int or workout_id <= 0 for workout_id in workout_ids)
                            or len(set(workout_ids)) != len(workout_ids)
                        ):
                            raise RuntimeError("workout_generation_incomplete")
                        logger.info("apply_plan_rpc_success", workout_ids=workout_ids)
                        return workout_ids
                    except httpx.HTTPStatusError as e:
                        logger.error(
                            "apply_plan_rpc_http_error",
                            url=url,
                            status_code=e.response.status_code,
                            body=e.response.text,
                        )
                    except httpx.RequestError as e:
                        logger.error("apply_plan_rpc_failed", url=url, error=(str(e) or repr(e)))

        logger.warning("apply_plan_rpc_all_failed", applied_plan_id=applied_plan_id)
        return None

    async def apply_plan(
        self,
        plan_id: int,
        compute: ApplyPlanComputeSettings,
        user_max_ids: list[int],
        *,
        replace_active: bool = False,
        progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> AppliedCalendarPlanResponse:
        import time

        from ..rpc import get_rpe_metrics, reset_rpe_metrics

        start_time = time.time()
        applied_plan_id: int | None = None
        committed = False
        reset_rpe_metrics()  # Reset metrics for this run

        logger.info(
            "apply_plan_started",
            plan_id=plan_id,
            user_id=self._require_user_id(),
            compute_weights=compute.compute_weights,
            rounding_step=compute.rounding_step,
            rounding_mode=compute.rounding_mode,
            generate_workouts=compute.generate_workouts,
            user_max_ids=user_max_ids,
            start_date=compute.start_date,
        )
        try:
            user_id = self._require_user_id()
            headers = self._auth_headers()

            stmt = (
                select(CalendarPlan)
                .options(
                    selectinload(CalendarPlan.mesocycles)
                    .selectinload(Mesocycle.microcycles)
                    .selectinload(Microcycle.plan_workouts)
                    .selectinload(PlanWorkout.exercises)
                    .selectinload(PlanExercise.sets)
                )
                .where(
                    CalendarPlan.id == plan_id,
                    or_(CalendarPlan.user_id == user_id, CalendarPlan.is_public.is_(True)),
                )
            )
            result = await self.db.execute(stmt)
            base_plan = result.scalars().first()
            if not base_plan:
                raise ValueError(f"План с ID {plan_id} не найден")

            root_plan_id = base_plan.root_plan_id if base_plan.root_plan_id is not None else base_plan.id

            stmt = (
                select(Mesocycle)
                .join(Mesocycle.calendar_plan)
                .where(Mesocycle.calendar_plan_id == plan_id)
                .order_by(Mesocycle.order_index.asc(), Mesocycle.id.asc())
            )
            result = await self.db.execute(stmt)
            mesocycles = result.scalars().all()
            if not mesocycles:
                raise ValueError("План должен содержать хотя бы один мезоцикл")

            stmt = (
                select(Microcycle)
                .options(
                    selectinload(Microcycle.plan_workouts)
                    .selectinload(PlanWorkout.exercises)
                    .selectinload(PlanExercise.sets)
                )
                .join(Microcycle.mesocycle)
                .join(Mesocycle.calendar_plan)
                .where(Microcycle.mesocycle_id.in_([m.id for m in mesocycles]))
                .order_by(Microcycle.order_index.asc(), Microcycle.id.asc())
            )
            result = await self.db.execute(stmt)
            microcycles = result.scalars().all()

            required_exercises: set[int] = set()
            for mc in microcycles:
                for workout in mc.plan_workouts:
                    for exercise in workout.exercises:
                        required_exercises.add(exercise.exercise_definition_id)

            selected_user_maxes = await self._fetch_user_maxes_by_ids(user_max_ids) if user_max_ids else []
            logger.info(
                "user_maxes_fetched",
                requested_ids=user_max_ids,
                fetched_count=len(selected_user_maxes),
                fetched_data=selected_user_maxes,
            )

            def _pick_preferred(existing: dict | None, candidate: dict | None) -> dict | None:
                if candidate is None:
                    return existing
                if existing is None:
                    return candidate
                try:
                    existing_weight = float(existing.get("max_weight") or 0)
                except (TypeError, ValueError):
                    existing_weight = 0.0
                try:
                    candidate_weight = float(candidate.get("max_weight") or 0)
                except (TypeError, ValueError):
                    candidate_weight = 0.0
                return candidate if candidate_weight >= existing_weight else existing

            user_max_by_exercise: dict[int, dict] = {}
            for um in selected_user_maxes:
                ex_id = um.get("exercise_id")
                if ex_id is not None:
                    user_max_by_exercise[int(ex_id)] = _pick_preferred(user_max_by_exercise.get(int(ex_id)), um)

            missing_exercises = required_exercises - set(user_max_by_exercise.keys())
            if missing_exercises:
                fetched = await self._fetch_user_maxes(list(missing_exercises))
                for um in fetched or []:
                    ex_id = um.get("exercise_id")
                    if ex_id is not None:
                        user_max_by_exercise[int(ex_id)] = _pick_preferred(user_max_by_exercise.get(int(ex_id)), um)

            user_maxes = list(user_max_by_exercise.values())
            await self._ensure_exercises_present(required_exercises)
            exercise_metadata = await self._fetch_exercise_metadata(required_exercises)
            exercise_scope = self._build_exercise_scope(exercise_metadata)

            await self._lock_and_check_active_plan(replace_active=replace_active)

            stmt = (
                update(AppliedCalendarPlan)
                .where(
                    AppliedCalendarPlan.is_active.is_(True),
                    AppliedCalendarPlan.user_id == user_id,
                )
                .values(is_active=False)
            )
            await self.db.execute(stmt)

            start_date = compute.start_date or datetime.now(UTC)
            applied_plan = AppliedCalendarPlan(
                calendar_plan_id=plan_id,
                start_date=start_date,
                user_id=user_id,
                is_active=True,
                status="active",
            )
            total_days = 0
            for mc in microcycles:
                if mc.days_count is not None:
                    total_days += mc.days_count
                else:
                    total_days += len(mc.plan_workouts)
            applied_plan.end_date = applied_plan.start_date + timedelta(days=total_days)
            applied_plan.start_date = applied_plan.start_date.replace(tzinfo=None)
            applied_plan.end_date = applied_plan.end_date.replace(tzinfo=None)
            self.db.add(applied_plan)
            await self.db.flush()
            applied_plan_id = applied_plan.id

            calculated_schedule: dict[str, list[dict[str, Any]]] = {}

            def round_to_step(value: float) -> float:
                step = compute.rounding_step
                mode = compute.rounding_mode
                if step <= 0:
                    return value
                ratio = value / step
                if mode == RoundingMode.floor:
                    return math.floor(ratio) * step
                if mode == RoundingMode.ceil:
                    return math.ceil(ratio) * step
                return round(ratio) * step

            plan_order = 0
            current_day_offset = 0
            meso_id_to_micro: dict[int, list[Microcycle]] = {}
            for mc in microcycles:
                meso_id_to_micro.setdefault(mc.mesocycle_id, []).append(mc)

            effective_1rms: dict[int, float] = {}
            for um in user_maxes:
                base_true = await workout_calculation.WorkoutCalculator.get_true_1rm_from_user_max(um, headers=headers)
                effective_1rms[um["exercise_id"]] = float(base_true if base_true is not None else um["max_weight"])

            workout_weight_settings = []
            logger.info(
                "effective_1rms_initialized",
                user_maxes_count=len(user_maxes),
                effective_1rms=effective_1rms,
                user_max_by_exercise=user_max_by_exercise,
                required_exercises=required_exercises,
            )

            workouts_to_generate: list[dict[str, Any]] = []
            for mi, meso in enumerate(mesocycles, start=1):
                for mci, mc in enumerate(meso_id_to_micro.get(meso.id, []), start=1):
                    schedule_dict: dict[str, list[dict[str, Any]]] = defaultdict(list)
                    for workout in sorted(mc.plan_workouts, key=lambda w: (w.order_index, w.id)):
                        workout_data = {"exercises": [], "nutrition_plan": workout.nutrition_plan}
                        for exercise in workout.exercises:
                            sets_data = []
                            for s in exercise.sets:
                                sets_data.append(
                                    {
                                        "set_type": getattr(s, "set_type", None),
                                        "intensity": s.intensity,
                                        "effort": s.effort,
                                        "volume": s.volume,
                                        "subsets": getattr(s, "subsets", None),
                                    }
                                )
                            workout_data["exercises"].append(
                                {
                                    "exercise_id": exercise.exercise_definition_id,
                                    "sets": sets_data,
                                }
                            )
                        schedule_dict[workout.day_label].append(workout_data)

                    if not schedule_dict:
                        continue

                    micro_len = mc.days_count or 0
                    if micro_len <= 0:
                        micro_len = max(len(schedule_dict) if schedule_dict else 0, len(mc.plan_workouts))
                        if micro_len == 0:
                            micro_len = 7

                    indexed_schedule: dict[int, tuple[str, list[dict[str, Any]]]] = {}
                    fallback_idx = 0
                    for raw_label, workouts in schedule_dict.items():
                        label_str = str(raw_label) if raw_label is not None else ""
                        day_idx_local: int | None = None
                        if label_str:
                            m = re.search(r"\bDay\s*(\d+)\b", label_str, flags=re.IGNORECASE)
                            if m:
                                try:
                                    day_idx_local = int(m.group(1))
                                except ValueError:
                                    day_idx_local = None
                        if day_idx_local is None:
                            fallback_idx += 1
                            day_idx_local = fallback_idx

                        existing = indexed_schedule.get(day_idx_local)
                        if existing is not None:
                            existing_label, existing_list = existing
                            existing_list.extend(workouts)
                            if not existing_label and label_str:
                                existing_label = label_str
                            indexed_schedule[day_idx_local] = (existing_label, existing_list)
                        else:
                            indexed_schedule[day_idx_local] = (label_str, list(workouts))

                    if indexed_schedule:
                        try:
                            max_label_idx = max(indexed_schedule.keys())
                            if max_label_idx > micro_len:
                                micro_len = max_label_idx
                        except ValueError:
                            pass

                    for local_day in range(1, micro_len + 1):
                        day_label_str, workouts_for_day = indexed_schedule.get(local_day, (f"Day {local_day}", []))
                        label = f"M{mi}-MC{mci}-D{local_day}: {day_label_str}"
                        calculated_schedule[label] = []

                        if not workouts_for_day:
                            current_day_offset += 1
                            continue

                        for workout_index, workout_payload in enumerate(workouts_for_day, start=1):
                            workout_exercises: list[dict[str, Any]] = []

                            # Process exercises in parallel
                            async def process_exercise(
                                exercise: dict[str, Any],
                            ) -> tuple[dict[str, Any], dict[str, Any]]:
                                user_max = user_max_by_exercise.get(exercise["exercise_id"])
                                calculated_sets: list[dict[str, Any]] = []
                                instance_sets: list[dict[str, Any]] = []

                                async def _compute_one(*, intensity, effort, volume):
                                    logger.info(
                                        "compute_one_called",
                                        exercise_id=exercise["exercise_id"],
                                        intensity=intensity,
                                        effort=effort,
                                        volume=volume,
                                        compute_weights=compute.compute_weights,
                                        has_user_max=user_max is not None,
                                    )
                                    try:
                                        if intensity is not None and effort is not None and volume is None:
                                            logger.info(
                                                "calling_get_volume",
                                                intensity=intensity,
                                                effort=effort,
                                                exercise_id=exercise["exercise_id"],
                                            )
                                            volume = await get_volume(
                                                intensity=intensity, effort=effort, headers=headers
                                            )
                                            logger.info(
                                                "get_volume_result",
                                                volume=volume,
                                                exercise_id=exercise["exercise_id"],
                                            )
                                        elif volume is not None and effort is not None and intensity is None:
                                            logger.info(
                                                "calling_get_intensity",
                                                volume=volume,
                                                effort=effort,
                                                exercise_id=exercise["exercise_id"],
                                            )
                                            intensity = await get_intensity(
                                                volume=volume, effort=effort, headers=headers
                                            )
                                            logger.info(
                                                "get_intensity_result",
                                                intensity=intensity,
                                                exercise_id=exercise["exercise_id"],
                                            )
                                        elif volume is not None and intensity is not None and effort is None:
                                            logger.info(
                                                "calling_get_effort",
                                                volume=volume,
                                                intensity=intensity,
                                                exercise_id=exercise["exercise_id"],
                                            )
                                            effort = await get_effort(
                                                volume=volume, intensity=intensity, headers=headers
                                            )
                                            logger.info(
                                                "get_effort_result",
                                                effort=effort,
                                                exercise_id=exercise["exercise_id"],
                                            )
                                    except Exception as e:
                                        logger.error(
                                            "rpe_compute_failed",
                                            exercise_id=exercise["exercise_id"],
                                            intensity=intensity,
                                            effort=effort,
                                            volume=volume,
                                            error=str(e),
                                            exc_info=True,
                                        )

                                    weight = None

                                    # Handle exercises with user_max data
                                    if compute.compute_weights and intensity is not None and user_max is not None:
                                        eff_1rm = effective_1rms.get(user_max["exercise_id"])
                                        if eff_1rm is None:
                                            true_1rm = (
                                                await workout_calculation.WorkoutCalculator.get_true_1rm_from_user_max(
                                                    user_max, headers=headers
                                                )
                                            )
                                            eff_1rm = (
                                                float(true_1rm)
                                                if true_1rm is not None
                                                else float(user_max["max_weight"])
                                            )
                                            effective_1rms[user_max["exercise_id"]] = eff_1rm
                                        raw = eff_1rm * (float(intensity) / 100.0)
                                        weight = round_to_step(raw)

                                    # Handle exercises without user_max data (separate if, not elif)
                                    if compute.compute_weights and intensity is not None and user_max is None:
                                        # Continue generation without weight when no user_max available
                                        weight = None

                                    return intensity, effort, volume, weight

                                for set_data in exercise["sets"]:
                                    set_type = set_data.get("set_type") or "normal"
                                    set_type = str(set_type).strip().lower()
                                    subsets = set_data.get("subsets")

                                    if (
                                        set_type in {"drop", "cluster", "rest_pause"}
                                        and isinstance(subsets, list)
                                        and subsets
                                    ):
                                        computed_subsets: list[dict[str, Any]] = []
                                        for sub in subsets:
                                            if not isinstance(sub, dict):
                                                continue
                                            i0 = sub.get("intensity")
                                            e0 = sub.get("effort", sub.get("rpe"))
                                            v0 = sub.get("volume", sub.get("reps"))
                                            intensity, effort, volume, weight = await _compute_one(
                                                intensity=i0,
                                                effort=e0,
                                                volume=v0,
                                            )
                                            calculated = {
                                                "intensity": intensity,
                                                "effort": effort,
                                                "volume": volume,
                                                "working_weight": weight,
                                            }
                                            calculated_sets.append(calculated)
                                            computed_subsets.append(
                                                {
                                                    **sub,
                                                    **calculated,
                                                    "reps": volume,
                                                    "weight": weight,
                                                    "rpe": effort,
                                                }
                                            )
                                        instance_sets.append({"set_type": set_type, "subsets": computed_subsets})
                                    else:
                                        intensity, effort, volume, weight = await _compute_one(
                                            intensity=set_data.get("intensity"),
                                            effort=set_data.get("effort"),
                                            volume=set_data.get("volume"),
                                        )
                                        calculated_sets.append(
                                            {
                                                "intensity": intensity,
                                                "effort": effort,
                                                "volume": volume,
                                                "working_weight": weight,
                                            }
                                        )
                                        instance_sets.append(
                                            {
                                                **calculated_sets[-1],
                                                "set_type": set_type if set_type != "normal" else None,
                                            }
                                        )

                                calculated_result = {"exercise_id": exercise["exercise_id"], "sets": calculated_sets}
                                workout_exercise_result = {
                                    "exercise_id": exercise["exercise_id"],
                                    "sets": [dict(s, exercise_id=exercise["exercise_id"]) for s in instance_sets],
                                }
                                return calculated_result, workout_exercise_result

                            # Process all exercises in parallel
                            exercise_tasks = [process_exercise(ex) for ex in workout_payload.get("exercises", [])]
                            exercise_results = await asyncio.gather(*exercise_tasks, return_exceptions=True)

                            # Collect results maintaining order
                            for i, result in enumerate(exercise_results):
                                if isinstance(result, Exception):
                                    logger.error(
                                        "exercise_processing_failed",
                                        exercise_index=i,
                                        error=str(result),
                                        exc_info=True,
                                    )
                                    continue

                                calculated_result, workout_exercise_result = result
                                calculated_schedule[label].append(calculated_result)
                                workout_exercises.append(workout_exercise_result)

                            workout_name = f"{label} - Workout {workout_index}"
                            workouts_to_generate.append(
                                {
                                    "name": workout_name,
                                    "scheduled_for": (
                                        applied_plan.start_date + timedelta(days=current_day_offset)
                                    ).isoformat(),
                                    "plan_order_index": plan_order,
                                    "exercises": workout_exercises,
                                    "nutrition_plan": workout_payload.get("nutrition_plan"),
                                }
                            )

                            workout_weight_settings.append(
                                self._macro_weight_settings(workout_exercises, effective_1rms, compute)
                            )
                            plan_order += 1
                            current_day_offset += 1

                    self._apply_normalization(
                        effective_1rms,
                        mc.normalization_value,
                        mc.normalization_unit,
                        mc.normalization_rules,
                        exercise_scope,
                    )

            total_workouts = len(workouts_to_generate)
            if progress is not None:
                with contextlib.suppress(Exception):
                    progress(
                        {
                            "stage": "schedule_built",
                            "workouts_total": total_workouts,
                            "workouts_done": 0,
                        }
                    )

            if compute.generate_workouts:
                from ..models.calendar import AppliedPlanWorkout

                chunk_size_raw = (os.getenv("WORKOUT_GENERATION_CHUNK_SIZE") or "").strip()
                try:
                    chunk_size = int(chunk_size_raw) if chunk_size_raw else 10
                except ValueError:
                    chunk_size = 10
                if chunk_size <= 0:
                    chunk_size = total_workouts if total_workouts > 0 else 1

                generated_ids: list[int] = []
                done = 0

                for start in range(0, total_workouts, chunk_size):
                    chunk = workouts_to_generate[start : start + chunk_size]

                    if progress is not None:
                        with contextlib.suppress(Exception):
                            progress(
                                {
                                    "stage": "generating_workouts",
                                    "workouts_total": total_workouts,
                                    "workouts_done": done,
                                    "workouts_remaining": max(total_workouts - done, 0),
                                }
                            )

                    logger.info(
                        "apply_plan_before_rpc_call",
                        chunk_count=len(chunk),
                        compute_weights=compute.compute_weights,
                        chunk_sample=chunk[0] if chunk else None,
                    )
                    chunk_ids = await self._generate_workouts_via_rpc(applied_plan.id, chunk, compute)
                    if not chunk_ids or any(workout_id in generated_ids for workout_id in chunk_ids):
                        raise RuntimeError("workout_generation_failed")

                    if chunk_ids:
                        for i, workout_id in enumerate(chunk_ids):
                            applied_workout = AppliedPlanWorkout(
                                applied_plan_id=applied_plan.id,
                                workout_id=workout_id,
                                order_index=start + i,
                                nutrition_plan=chunk[i].get("nutrition_plan"),
                                macro_weight_settings=workout_weight_settings[start + i],
                            )
                            self.db.add(applied_workout)
                        await self.db.flush()

                        generated_ids.extend(chunk_ids)
                        done = min(len(generated_ids), total_workouts)

                    if progress is not None:
                        with contextlib.suppress(Exception):
                            progress(
                                {
                                    "stage": "workouts_generated",
                                    "workouts_total": total_workouts,
                                    "workouts_done": done,
                                    "workouts_remaining": max(total_workouts - done, 0),
                                }
                            )

            try:
                applied_plan.planned_sessions_total = len(workouts_to_generate)
            except Exception:
                applied_plan.planned_sessions_total = None

            calendar_plan_response = CalendarPlanService._get_plan_response(base_plan)

            selected_user_maxes_by_id = {um.get("id"): um for um in selected_user_maxes if um.get("id") is not None}
            ordered_user_maxes = [selected_user_maxes_by_id.get(uid) for uid in user_max_ids] if user_max_ids else []
            ordered_user_maxes = [um for um in ordered_user_maxes if um]

            applied_plan.user_max_ids = [um["id"] for um in ordered_user_maxes]
            self.db.add(applied_plan)

            adopter_insert = (
                insert(PlanAdopter)
                .values(
                    root_plan_id=int(root_plan_id),
                    adopter_user_id=user_id,
                    first_applied_at=applied_plan.start_date,
                )
                .on_conflict_do_nothing(index_elements=["root_plan_id", "adopter_user_id"])
            )
            await self.db.execute(adopter_insert)
            await self.db.commit()
            committed = True
            await self.db.refresh(applied_plan)

            applied_plan_response = AppliedCalendarPlanResponse(
                id=applied_plan.id,
                calendar_plan_id=applied_plan.calendar_plan_id,
                start_date=applied_plan.start_date,
                end_date=applied_plan.end_date,
                is_active=applied_plan.is_active,
                status=applied_plan.status,
                planned_sessions_total=applied_plan.planned_sessions_total,
                actual_sessions_completed=applied_plan.actual_sessions_completed,
                adherence_pct=applied_plan.adherence_pct,
                notes=applied_plan.notes,
                dropout_reason=applied_plan.dropout_reason,
                dropped_at=applied_plan.dropped_at,
                calendar_plan=calendar_plan_response,
                user_maxes=[
                    UserMaxResponse(
                        id=um["id"],
                        exercise_id=um["exercise_id"],
                        max_weight=um["max_weight"],
                        rep_max=um["rep_max"],
                    )
                    for um in ordered_user_maxes
                ],
                next_workout=None,
            )

            elapsed_time = time.time() - start_time
            rpe_metrics = get_rpe_metrics()
            logger.info(
                "apply_plan_completed",
                plan_id=plan_id,
                user_id=user_id,
                elapsed_seconds=round(elapsed_time, 2),
                rpe_metrics=rpe_metrics,
                total_workouts=total_workouts,
            )

            return applied_plan_response
        except Exception:
            await self.db.rollback()
            if applied_plan_id is not None and not committed:
                try:
                    await self._cleanup_failed_application(applied_plan_id)
                except Exception:
                    logger.exception("failed_application_cleanup_failed", applied_plan_id=applied_plan_id)
                    from ..tasks.apply_plan_tasks import cleanup_failed_application_task

                    try:
                        cleanup_failed_application_task.delay(
                            user_id=self._require_user_id(), applied_plan_id=applied_plan_id
                        )
                    except Exception:
                        logger.exception("failed_application_cleanup_enqueue_failed", applied_plan_id=applied_plan_id)
            raise

    async def get_applied_plan_by_id(self, plan_id: int) -> AppliedCalendarPlan | None:
        try:
            user_id = self._require_user_id()
            stmt = (
                select(AppliedCalendarPlan)
                .options(
                    selectinload(AppliedCalendarPlan.calendar_plan)
                    .selectinload(CalendarPlan.mesocycles)
                    .selectinload(Mesocycle.microcycles)
                    .selectinload(Microcycle.plan_workouts)
                    .selectinload(PlanWorkout.exercises)
                    .selectinload(PlanExercise.sets),
                    selectinload(AppliedCalendarPlan.workouts),
                )
                .where(
                    AppliedCalendarPlan.id == plan_id,
                    AppliedCalendarPlan.user_id == user_id,
                )
            )
            result = await self.db.execute(stmt)
            return result.scalars().first()
        except Exception:
            logger.exception("get_applied_plan_by_id_failed", plan_id=plan_id)
            return None

    async def get_flattened_plan_workouts(self, applied_plan_id: int) -> list[dict[str, Any]]:
        plan = await self.get_applied_plan_by_id(applied_plan_id)
        if not plan or not plan.calendar_plan:
            return []

        mesocycles = sorted(
            plan.calendar_plan.mesocycles or [],
            key=lambda m: (m.order_index if m.order_index is not None else 0, m.id),
        )

        flattened_workouts = []
        current_global_index = 0

        for meso in mesocycles:
            meso_name = meso.name or "Unnamed Meso"

            microcycles = sorted(
                meso.microcycles or [],
                key=lambda mc: (mc.order_index if mc.order_index is not None else 0, mc.id),
            )

            for micro in microcycles:
                micro_name = micro.name or "Microcycle"

                p_workouts = sorted(
                    micro.plan_workouts or [],
                    key=lambda pw: (pw.order_index if pw.order_index is not None else 0, pw.id),
                )

                for pw in p_workouts:
                    exercises_data = []
                    for ex in pw.exercises or []:
                        sets_data = []
                        for s in ex.sets or []:
                            sets_data.append(
                                {
                                    "volume": s.volume,
                                    "intensity": s.intensity,
                                    "effort": s.effort,
                                    "working_weight": s.working_weight,
                                    "tempo": s.tempo,
                                    "rest_seconds": s.rest_seconds,
                                }
                            )
                        exercises_data.append(
                            {
                                "exercise_definition_id": ex.exercise_definition_id,
                                "sets": sets_data,
                                "notes": ex.notes,
                            }
                        )

                    flattened_workouts.append(
                        {
                            "plan_workout_id": pw.id,
                            "name": pw.name,
                            "day_label": pw.day_label,
                            "order_index": pw.order_index,
                            "meso_name": meso_name,
                            "micro_name": micro_name,
                            "micro_id": micro.id,
                            "micro_days_count": micro.days_count,
                            "meso_id": meso.id,
                            "exercises": exercises_data,
                            "global_index": current_global_index,
                        }
                    )
                    current_global_index += 1

        return flattened_workouts

    async def get_user_applied_plans(self) -> list[AppliedCalendarPlanResponse]:
        try:
            user_id = self._require_user_id()
            stmt = (
                select(AppliedCalendarPlan)
                .options(
                    selectinload(AppliedCalendarPlan.calendar_plan)
                    .selectinload(CalendarPlan.mesocycles)
                    .selectinload(Mesocycle.microcycles)
                    .selectinload(Microcycle.plan_workouts)
                    .selectinload(PlanWorkout.exercises)
                    .selectinload(PlanExercise.sets),
                    selectinload(AppliedCalendarPlan.workouts),
                )
                .where(AppliedCalendarPlan.user_id == user_id)
                .order_by(AppliedCalendarPlan.start_date.desc())
            )
            result = await self.db.execute(stmt)
            plans = result.scalars().all()

            response = []
            for p in plans:
                calendar_plan_response = CalendarPlanResponse(
                    id=p.calendar_plan.id,
                    name=p.calendar_plan.name,
                    duration_weeks=p.calendar_plan.duration_weeks,
                    is_active=p.calendar_plan.is_active,
                    mesocycles=[
                        MesocycleResponse(
                            id=m.id,
                            name=m.name,
                            order_index=m.order_index,
                            weeks_count=m.weeks_count,
                            microcycle_length_days=m.microcycle_length_days,
                            microcycles=[
                                MicrocycleResponse(
                                    id=mc.id,
                                    name=mc.name,
                                    order_index=mc.order_index,
                                    normalization_value=mc.normalization_value,
                                    normalization_unit=mc.normalization_unit,
                                    days_count=mc.days_count,
                                )
                                for mc in m.microcycles
                            ],
                        )
                        for m in p.calendar_plan.mesocycles
                    ],
                )

                response.append(
                    AppliedCalendarPlanResponse(
                        id=p.id,
                        calendar_plan_id=p.calendar_plan_id,
                        start_date=p.start_date,
                        end_date=p.end_date,
                        is_active=p.is_active,
                        calendar_plan=calendar_plan_response,
                        next_workout=None,
                    )
                )

            return response
        except Exception:
            logger.exception("get_user_applied_plans_failed")
            return []

    async def get_active_plan(self) -> AppliedCalendarPlan | None:
        user_id = self._require_user_id()
        stmt = (
            select(AppliedCalendarPlan)
            .options(
                selectinload(AppliedCalendarPlan.calendar_plan)
                .selectinload(CalendarPlan.mesocycles)
                .selectinload(Mesocycle.microcycles)
                .selectinload(Microcycle.plan_workouts)
                .selectinload(PlanWorkout.exercises)
                .selectinload(PlanExercise.sets),
                selectinload(AppliedCalendarPlan.workouts),
            )
            .where(
                AppliedCalendarPlan.is_active.is_(True),
                AppliedCalendarPlan.user_id == user_id,
            )
            .order_by(AppliedCalendarPlan.start_date.desc(), AppliedCalendarPlan.id.desc())
        )
        result = await self.db.execute(stmt)
        return result.scalars().first()

    async def advance_current_index(
        self, applied_plan_id: int, by: int = 1, observation_workout_id: int | None = None
    ) -> int | None:
        try:
            user_id = self._require_user_id()
            stmt = (
                select(AppliedCalendarPlan)
                .options(selectinload(AppliedCalendarPlan.workouts))
                .where(
                    AppliedCalendarPlan.id == applied_plan_id,
                    AppliedCalendarPlan.user_id == user_id,
                )
                .with_for_update()
            )
            res = await self.db.execute(stmt)
            plan = res.scalars().first()
            if not plan:
                return None
            current = int(getattr(plan, "current_workout_index", 0) or 0)
            if observation_workout_id is not None:
                observed = next((w for w in plan.workouts if w.workout_id == observation_workout_id), None)
                if observed is None:
                    return None
                if observed.session_advanced:
                    return current
                observed.session_advanced = True
            try:
                step = int(by)
            except (TypeError, ValueError):
                step = 1
            max_idx = 0
            try:
                if plan.workouts:
                    max_idx = max(
                        (int(w.order_index) for w in plan.workouts if w.order_index is not None),
                        default=0,
                    )
            except (TypeError, ValueError):
                max_idx = 0
            new_val = current + (step if step > 0 else 1)

            cap = max_idx + 1
            if new_val > cap:
                new_val = cap
            plan.current_workout_index = new_val
            await self.db.commit()
            return new_val
        except Exception:
            logger.exception("advance_current_index_failed", applied_plan_id=applied_plan_id)
            return None

    async def cancel_applied_plan(
        self,
        applied_plan_id: int,
        *,
        dropout_reason: str | None = None,
    ) -> AppliedCalendarPlan | None:
        user_id = self._require_user_id()
        try:
            stmt = select(AppliedCalendarPlan).where(
                AppliedCalendarPlan.id == applied_plan_id,
                AppliedCalendarPlan.user_id == user_id,
            )
            res = await self.db.execute(stmt)
            plan = res.scalars().first()
            if not plan:
                return None

            plan.is_active = False

            if not plan.status:
                plan.status = "cancelled"
            if dropout_reason:
                plan.dropout_reason = dropout_reason[:64]
            plan.dropped_at = datetime.utcnow()

            await self.db.commit()
            await self.db.refresh(plan)
            return plan
        except Exception:
            await self.db.rollback()
            logger.exception("cancel_applied_plan_failed", applied_plan_id=applied_plan_id)
            return None

    def _apply_normalization(
        self,
        effective_1rms: dict[int, float],
        value: float | None,
        unit: str | None,
        rules: list[dict] | None = None,
        exercise_scope: dict[str, dict[str, set[int]]] | None = None,
    ) -> None:
        def _apply_to_exercises(exercise_ids: list[int], adj_value: float, adj_unit: str) -> None:
            normalized_unit = (adj_unit or "").lower()
            if normalized_unit in {"percentage", "%"}:
                for exercise_id in exercise_ids:
                    current = effective_1rms.get(exercise_id)
                    if current is None:
                        continue
                    effective_1rms[exercise_id] = current * (1 + adj_value / 100.0)
            elif normalized_unit in {"absolute", "kg"}:
                for exercise_id in exercise_ids:
                    current = effective_1rms.get(exercise_id)
                    if current is None:
                        continue
                    effective_1rms[exercise_id] = current + adj_value

        if value is not None and unit is not None:
            _apply_to_exercises(list(effective_1rms.keys()), value, unit)

        if not rules:
            return

        muscle_group_index = (exercise_scope or {}).get("by_muscle_group") or {}
        target_muscle_index = (exercise_scope or {}).get("by_target_muscle") or {}

        for rule in rules or []:
            exercise_ids = rule.get("exercise_ids") or []
            muscle_groups = rule.get("muscle_groups") or []
            target_muscles = rule.get("target_muscles") or []
            rule_value = rule.get("value")
            rule_unit = rule.get("unit")
            if rule_value is None or rule_unit is None:
                continue

            scoped_ids: set[int] = set()

            for raw_id in exercise_ids:
                try:
                    scoped_ids.add(int(raw_id))
                except (TypeError, ValueError):
                    continue

            for mg in muscle_groups:
                key = (mg or "").strip().lower()
                if key and key in muscle_group_index:
                    scoped_ids.update(muscle_group_index[key])

            for tm in target_muscles:
                key = (tm or "").strip().lower()
                if key and key in target_muscle_index:
                    scoped_ids.update(target_muscle_index[key])

            if not scoped_ids:
                continue

            _apply_to_exercises(sorted(scoped_ids), rule_value, rule_unit)

    async def inject_mesocycle_into_applied_plan(
        self,
        applied_plan_id: int,
        *,
        mode: str,
        template_id: int | None = None,
        source_mesocycle_id: int | None = None,
        placement: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            stmt = (
                select(AppliedCalendarPlan)
                .options(selectinload(AppliedCalendarPlan.workouts))
                .where(
                    AppliedCalendarPlan.id == applied_plan_id,
                    AppliedCalendarPlan.user_id == self.user_id,
                )
            )
            res = await self.db.execute(stmt)
            plan = res.scalars().first()
            if not plan:
                return {"applied": False, "reason": "applied_plan_not_found"}

            headers = self._auth_headers()

            workouts_to_generate: list[dict[str, Any]] = []
            eff_mode = mode or ""
            if not eff_mode:
                eff_mode = (
                    "by_Template"
                    if template_id is not None
                    else ("by_Existing" if source_mesocycle_id is not None else "")
                )
            if eff_mode == "by_Template" and template_id is not None:
                tpl_svc = TemplateService(self.db, self.user_id)
                tpl = await tpl_svc.get_template(int(template_id))
                workouts_to_generate = self._build_workouts_from_template_response(tpl)
            elif eff_mode == "by_Existing" and source_mesocycle_id is not None:
                workouts_to_generate = await self._build_workouts_from_existing_mesocycle(int(source_mesocycle_id))
            else:
                return {"applied": False, "reason": "invalid_params"}

            if not workouts_to_generate:
                return {"applied": False, "reason": "empty_schedule"}

            anchor_index = -1
            if isinstance(placement, dict):
                mode_str = str(placement.get("mode") or "").strip()
                poi = placement.get("plan_order_index")
                if poi is not None:
                    try:
                        anchor_index = int(poi)
                    except (TypeError, ValueError):
                        anchor_index = -1
                if anchor_index < 0 and mode_str == "Insert_After_Workout":
                    return {"applied": False, "reason": "invalid_plan_order_index"}
                if anchor_index < 0 and mode_str == "Insert_After_Mesocycle":
                    try:
                        m_idx = int(placement.get("mesocycle_index"))
                    except (TypeError, ValueError):
                        m_idx = None
                    if m_idx is not None and m_idx >= 0:
                        try:
                            from ..models.calendar import CalendarPlan as _CP
                            from ..models.calendar import Mesocycle as _M
                            from ..models.calendar import Microcycle as _MC

                            stmt_cp = (
                                select(_CP)
                                .options(
                                    selectinload(_CP.mesocycles)
                                    .selectinload(_M.microcycles)
                                    .selectinload(_MC.plan_workouts)
                                )
                                .where(_CP.id == plan.calendar_plan_id)
                            )
                            res_cp = await self.db.execute(stmt_cp)
                            cp = res_cp.scalars().first()
                            cum = []
                            total = 0
                            if cp and cp.mesocycles:
                                for ms in sorted(cp.mesocycles, key=lambda x: (x.order_index or 0, x.id)):
                                    w_count = 0
                                    for mc in sorted(
                                        ms.microcycles or [],
                                        key=lambda x: (x.order_index or 0, x.id),
                                    ):
                                        w_count += len(getattr(mc, "plan_workouts", []) or [])
                                    total += w_count
                                    cum.append(total)
                            if cum:
                                anchor_index = cum[m_idx] - 1 if m_idx < len(cum) else -1
                        except Exception:
                            anchor_index = -1
            ordered = sorted(plan.workouts or [], key=lambda w: w.order_index)
            insert_pos = anchor_index + 1 if anchor_index >= 0 else (ordered[-1].order_index + 1 if ordered else 0)

            compute = ApplyPlanComputeSettings(
                compute_weights=True,
                rounding_step=2.5,
                rounding_mode=RoundingMode.nearest,
                generate_workouts=True,
                start_date=None,
            )

            baseline_date: datetime | None = None
            try:
                existing_ws = await self._fetch_workouts_for_applied_plan(plan.id)

                fut = [
                    w
                    for w in existing_ws
                    if (
                        w.get("plan_order_index") is not None
                        and int(w.get("plan_order_index")) >= insert_pos
                        and w.get("scheduled_for") is not None
                    )
                ]
                prev = [
                    w
                    for w in existing_ws
                    if (
                        w.get("plan_order_index") is not None
                        and int(w.get("plan_order_index")) < insert_pos
                        and w.get("scheduled_for") is not None
                    )
                ]

                def _parse(dt: str) -> datetime | None:
                    try:
                        return datetime.fromisoformat(dt)
                    except ValueError:
                        return None

                if fut:
                    fds = sorted(
                        [_parse(w.get("scheduled_for")) for w in fut if _parse(w.get("scheduled_for")) is not None]
                    )
                    if fds:
                        baseline_date = fds[0]
                if baseline_date is None and prev:
                    pds = sorted(
                        [_parse(w.get("scheduled_for")) for w in prev if _parse(w.get("scheduled_for")) is not None]
                    )
                    if pds:
                        baseline_date = pds[-1] + timedelta(days=1)
                if baseline_date is None and plan.start_date is not None:
                    baseline_date = plan.start_date
                if baseline_date is None:
                    baseline_date = datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
            except Exception:
                baseline_date = None

            try:
                if baseline_date is None:
                    baseline_date = datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
                for i, w in enumerate(workouts_to_generate):
                    w["plan_order_index"] = insert_pos + i

                    dt = baseline_date + timedelta(days=i)
                    w["scheduled_for"] = dt.isoformat()
            except Exception:
                logger.exception("inject_mesocycle_schedule_generation_failed", applied_plan_id=applied_plan_id)

            shift_count = len(workouts_to_generate)
            shift_summary = None
            if shift_count:
                try:
                    shift_summary = await self._shift_schedule_via_rpc(
                        applied_plan_id=plan.id,
                        from_order_index=insert_pos,
                        delta_days=shift_count,
                        delta_index=shift_count,
                        exclude_ids=[],
                        only_future=True,
                        baseline_date=baseline_date,
                    )
                except Exception:
                    shift_summary = None

                ok = False
                try:
                    if isinstance(shift_summary, dict):
                        ac = int(shift_summary.get("affected_count") or 0)

                        ok = ac >= 0
                    else:
                        ok = False
                except (TypeError, ValueError):
                    ok = False
                if not ok:
                    logger.warning(
                        "[APPLY_PLAN] Shift failed or returned invalid summary; "
                        "aborting generation | applied_plan_id=%s insert_pos=%s "
                        "count=%s summary=%s",
                        plan.id,
                        insert_pos,
                        shift_count,
                        shift_summary,
                    )
                    return {
                        "applied": False,
                        "reason": "shift_failed",
                        "shift_summary": shift_summary,
                    }

            logger.info(
                "inject_mesocycle_before_weight_check",
                workouts_to_generate_count=len(workouts_to_generate),
                has_compute_variable="compute" in locals(),
            )
            effective_1rms = {}
            if compute.compute_weights:
                logger.info(
                    "template_weight_calculation_start",
                    compute_weights=compute.compute_weights,
                    workouts_count=len(workouts_to_generate),
                )
                required_exercise_ids: set[int] = set()
                for w in workouts_to_generate:
                    for ex in w.get("exercises") or []:
                        ex_id = ex.get("exercise_id")
                        if isinstance(ex_id, int):
                            required_exercise_ids.add(ex_id)

                selected_user_maxes = []
                try:
                    um_ids = getattr(plan, "user_max_ids", None)
                    if um_ids:
                        selected_user_maxes = await self._fetch_user_maxes_by_ids(list(um_ids))
                except Exception as e:
                    logger.exception("_fetch_user_maxes_by_ids_failed", exc_info=e)
                    selected_user_maxes = []

                def _pick_preferred(existing: dict | None, candidate: dict | None) -> dict | None:
                    if candidate is None:
                        return existing
                    if existing is None:
                        return candidate
                    try:
                        ew = float(existing.get("max_weight") or 0)
                    except (TypeError, ValueError):
                        ew = 0.0
                    try:
                        cw = float(candidate.get("max_weight") or 0)
                    except (TypeError, ValueError):
                        cw = 0.0
                    return candidate if cw >= ew else existing

                user_max_by_ex: dict[int, dict] = {}
                for um in selected_user_maxes or []:
                    try:
                        exid = int(um.get("exercise_id"))
                    except (TypeError, ValueError):
                        continue
                    user_max_by_ex[exid] = _pick_preferred(user_max_by_ex.get(exid), um) or um

                missing_exercises = required_exercise_ids - set(user_max_by_ex.keys())
                if missing_exercises:
                    fetched = await self._fetch_user_maxes(list(missing_exercises))
                    for um in fetched or []:
                        try:
                            exid = int(um.get("exercise_id"))
                        except (TypeError, ValueError):
                            continue
                        if exid not in user_max_by_ex:
                            user_max_by_ex[exid] = um

                for exid, um in user_max_by_ex.items():
                    try:
                        true_1rm = await workout_calculation.WorkoutCalculator.get_true_1rm_from_user_max(
                            um, headers=headers
                        )
                    except Exception as e:
                        logger.exception("get_true_1rm_from_user_max_failed", exc_info=e)
                        true_1rm = None
                    try:
                        eff = float(true_1rm) if true_1rm is not None else float(um.get("max_weight") or 0)
                    except (TypeError, ValueError):
                        eff = 0.0
                    effective_1rms[exid] = eff

                def _round_to_step(value: float) -> float:
                    step = compute.rounding_step
                    mode = compute.rounding_mode
                    if step <= 0:
                        return value
                    ratio = value / step
                    if mode == RoundingMode.floor:
                        return math.floor(ratio) * step
                    if mode == RoundingMode.ceil:
                        return math.ceil(ratio) * step
                    return round(ratio) * step

                logger.info(
                    "template_weight_calculation_main_block",
                    compute_weights=compute.compute_weights,
                    workouts_to_generate_count=len(workouts_to_generate),
                )
                for w in workouts_to_generate:
                    logger.info(
                        "processing_workout",
                        workout_exercises=w.get("exercises"),
                        workout_keys=list(w.keys()) if isinstance(w, dict) else "not_dict",
                    )
                    for ex in w.get("exercises") or []:
                        ex_id = ex.get("exercise_id")
                        eff_1rm = effective_1rms.get(ex_id)
                        logger.info(
                            "workout_generation_weight_check",
                            exercise_id=ex_id,
                            eff_1rm=eff_1rm,
                        )
                        for s in ex.get("sets") or []:
                            intensity = s.get("intensity")
                            effort = s.get("effort")
                            volume = s.get("volume")
                            try:
                                if intensity is not None and effort is not None and volume is None:
                                    volume = await get_volume(intensity=intensity, effort=effort, headers=headers)
                                    s["volume"] = volume
                                elif volume is not None and effort is not None and intensity is None:
                                    intensity = await get_intensity(volume=volume, effort=effort, headers=headers)
                                    s["intensity"] = intensity
                                elif volume is not None and intensity is not None and effort is None:
                                    effort = await get_effort(volume=volume, intensity=intensity, headers=headers)
                                    s["effort"] = effort
                            except Exception as e:
                                logger.exception("calculate_set_values_failed", exc_info=e)

                            weight = None
                            try:
                                if eff_1rm is not None and intensity is not None:
                                    weight = _round_to_step(float(eff_1rm) * (float(intensity) / 100.0))
                                    logger.info(
                                        "workout_generation_weight_computed",
                                        exercise_id=ex_id,
                                        eff_1rm=eff_1rm,
                                        intensity=intensity,
                                        raw_weight=float(eff_1rm) * (float(intensity) / 100.0),
                                        final_weight=weight,
                                    )
                                else:
                                    logger.info(
                                        "workout_generation_weight_skipped",
                                        exercise_id=ex_id,
                                        eff_1rm=eff_1rm,
                                        intensity=intensity,
                                        reason="conditions_not_met",
                                    )
                            except (TypeError, ValueError) as e:
                                logger.error(
                                    "workout_generation_weight_error",
                                    exercise_id=ex_id,
                                    eff_1rm=eff_1rm,
                                    intensity=intensity,
                                    error=str(e),
                                )
                                weight = None
                            s["working_weight"] = weight

            workout_ids = await self._generate_workouts_via_rpc(applied_plan_id, workouts_to_generate, compute)
            if not workout_ids:
                return {"applied": False, "reason": "workout_generation_failed"}

            for w in sorted(plan.workouts or [], key=lambda w: w.order_index, reverse=True):
                if w.order_index >= insert_pos:
                    w.order_index = w.order_index + len(workout_ids)
            await self.db.flush()

            from ..models.calendar import (
                AppliedMesocycle,
                AppliedMicrocycle,
                AppliedPlanWorkout,
                AppliedWorkout,
            )

            meso_order = 0
            try:
                stmt_m = (
                    select(AppliedMesocycle)
                    .where(AppliedMesocycle.applied_plan_id == plan.id)
                    .order_by(AppliedMesocycle.order_index.desc(), AppliedMesocycle.id.desc())
                )
                r_m = await self.db.execute(stmt_m)
                last_m = r_m.scalars().first()
                meso_order = int(getattr(last_m, "order_index", -1) or -1) + 1 if last_m else 0
            except Exception as e:
                logger.exception("fetch_applied_mesocycle_order_failed", exc_info=e)
                meso_order = 0
            a_meso = AppliedMesocycle(
                applied_plan_id=plan.id,
                mesocycle_id=None,
                order_index=meso_order,
            )
            self.db.add(a_meso)
            await self.db.flush()

            a_micro = AppliedMicrocycle(
                applied_mesocycle_id=a_meso.id,
                microcycle_id=None,
                order_index=0,
            )
            self.db.add(a_micro)
            await self.db.flush()

            for i, wid in enumerate(workout_ids):
                apw = AppliedPlanWorkout(
                    applied_plan_id=plan.id,
                    workout_id=wid,
                    order_index=insert_pos + i,
                    macro_weight_settings=self._macro_weight_settings(
                        workouts_to_generate[i]["exercises"], effective_1rms, compute
                    ),
                )
                self.db.add(apw)
                aw = AppliedWorkout(
                    applied_microcycle_id=a_micro.id,
                    workout_id=wid,
                    order_index=i,
                )
                self.db.add(aw)
            await self.db.flush()

            try:
                cur = int(getattr(plan, "current_workout_index", 0) or 0)
                if insert_pos <= cur:
                    plan.current_workout_index = cur + len(workout_ids)
            except (TypeError, ValueError):
                pass
            await self.db.commit()

            try:
                await self.db.refresh(plan)
                total_days = 0

                try:
                    from ..models.calendar import CalendarPlan
                    from ..models.calendar import Mesocycle as _M
                    from ..models.calendar import Microcycle as _MC

                    stmt_cp = (
                        select(CalendarPlan)
                        .options(selectinload(CalendarPlan.mesocycles).selectinload(_M.microcycles))
                        .where(CalendarPlan.id == plan.calendar_plan_id)
                    )
                    res_cp = await self.db.execute(stmt_cp)
                    cp = res_cp.scalars().first()
                    if cp and cp.mesocycles:
                        for m in cp.mesocycles:
                            for mc in m.microcycles or []:
                                if mc.days_count is not None:
                                    total_days += int(mc.days_count)
                                else:
                                    total_days += max(1, len(getattr(mc, "plan_workouts", []) or []))
                except Exception as e:
                    logger.exception("fetch_calendar_plan_failed", exc_info=e)
                if total_days <= 0:
                    try:
                        applied_workouts_count = len(plan.workouts or [])
                    except TypeError:
                        applied_workouts_count = 0
                    total_days = max(1, applied_workouts_count)
                if plan.start_date is not None:
                    plan.end_date = plan.start_date + timedelta(days=total_days)

                    plan.end_date = plan.end_date.replace(tzinfo=None)
                    await self.db.commit()
            except Exception as e:
                logger.exception("update_plan_end_date_failed", exc_info=e)

            return {
                "applied": True,
                "inserted": len(workout_ids),
                "start_index": insert_pos,
                "workout_ids": workout_ids,
            }
        except Exception as e:
            logger.exception("apply_plan_failed", exc_info=e)
            return {"applied": False, "reason": "exception"}

    def _build_workouts_from_template_response(self, tpl_resp) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        try:
            for mc in sorted((tpl_resp.microcycles or []), key=lambda m: m.order_index or 0):
                schedule = mc.schedule or {}
                items = list(schedule.items())

                def _key(x):
                    raw = str(x[0]).strip() if x and x[0] is not None else ""
                    if not raw:
                        return 0
                    m = re.search(r"\bday\D*(\d+)\b", raw, flags=re.IGNORECASE)
                    if not m:
                        return 0
                    try:
                        return int(m.group(1))
                    except (TypeError, ValueError):
                        return 0

                for day_key, day_items in sorted(items, key=_key):
                    workout_exercises: list[dict[str, Any]] = []
                    for item in day_items or []:
                        ex_id = item.get("exercise_id") or item.get("exercise_list_id")
                        if ex_id is None:
                            continue
                        sets = []
                        for s in item.get("sets") or []:
                            sets.append(
                                {
                                    "exercise_id": int(ex_id),
                                    "intensity": s.get("intensity"),
                                    "effort": s.get("effort"),
                                    "volume": s.get("volume"),
                                    "working_weight": s.get("working_weight"),
                                }
                            )
                        workout_exercises.append(
                            {
                                "exercise_id": int(ex_id),
                                "sets": sets,
                            }
                        )
                    if workout_exercises:
                        day_idx: int | None = None
                        raw = str(day_key).strip() if day_key is not None else ""
                        if raw:
                            m = re.search(r"\bday\D*(\d+)\b", raw, flags=re.IGNORECASE)
                            if m:
                                try:
                                    day_idx = int(m.group(1))
                                except (TypeError, ValueError):
                                    day_idx = None
                        if day_idx is not None:
                            w_name = f"{tpl_resp.name}: Day {day_idx}"
                        else:
                            w_name = f"{tpl_resp.name}: {day_key!s}"
                        out.append(
                            {
                                "name": w_name,
                                "scheduled_for": None,
                                "plan_order_index": None,
                                "exercises": workout_exercises,
                            }
                        )
        except Exception:
            logger.exception("_build_workouts_from_template_response_failed")
            return []
        return out

    async def _fetch_workouts_for_applied_plan(self, applied_plan_id: int) -> list[dict[str, Any]]:
        base = os.getenv("WORKOUTS_SERVICE_URL", "http://workouts-service:8004")
        headers = self._auth_headers()
        url = urllib.parse.urljoin(base + "/", f"workouts/?applied_plan_id={applied_plan_id}")
        async with ServiceClient(timeout=15.0) as client:
            data = await client.get_json(url, headers=headers, default=[], applied_plan_id=applied_plan_id)
        return data if isinstance(data, list) else []

    async def _shift_schedule_via_rpc(
        self,
        *,
        applied_plan_id: int,
        from_order_index: int,
        delta_days: int,
        delta_index: int,
        exclude_ids: list[int],
        only_future: bool,
        baseline_date: datetime | None,
    ) -> dict[str, Any] | None:
        base = os.getenv("WORKOUTS_SERVICE_URL", "http://workouts-service:8004")
        headers = self._auth_headers()
        path = "workouts/schedule/shift-in-plan"
        url = urllib.parse.urljoin(base + "/", path)
        payload = {
            "applied_plan_id": applied_plan_id,
            "from_order_index": from_order_index,
            "delta_days": delta_days,
            "delta_index": delta_index,
            "exclude_ids": exclude_ids,
            "only_future": only_future,
            "baseline_date": baseline_date.isoformat() if baseline_date is not None else None,
        }
        async with ServiceClient(timeout=20.0) as client:
            resp = await client.post(
                url, headers=headers, json=payload, expected_status=200, applied_plan_id=applied_plan_id
            )
        return resp.data if resp.success else None

    async def get_plan_analytics(
        self,
        applied_plan_id: int,
        *,
        from_date: str | None = None,
        to_date: str | None = None,
        group_by: str | None = None,
        layers: list[str] | None = None,
        include_meta: bool = False,
        top_layers_limit: int = 20,
    ) -> dict[str, Any]:
        base = os.getenv("WORKOUTS_SERVICE_URL", "http://workouts-service:8004")
        headers = self._auth_headers()
        path = "workouts/analytics/in-plan"
        url = urllib.parse.urljoin(base + "/", path)
        params = {"applied_plan_id": applied_plan_id}
        if from_date:
            params["from"] = from_date
        if to_date:
            params["to"] = to_date
        if group_by:
            params["group_by"] = group_by
        if layers:
            params["layers"] = layers
        if include_meta:
            params["include_meta"] = "true"
            params["top_layers_limit"] = str(int(top_layers_limit))
        params["include_actual"] = "true"
        async with ServiceClient(timeout=20.0) as client:
            resp = await client.get(url, headers=headers, params=params, applied_plan_id=applied_plan_id)
        if not resp.success:
            raise ValueError(f"Failed to fetch analytics: status={resp.status_code}")
        data = resp.data

        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return {"items": []}

        def _safe_float(value: Any) -> float:
            try:
                if value is None:
                    return 0.0
                return float(value)
            except (TypeError, ValueError):
                return 0.0

        effort_values = []
        intensity_values = []
        volume_sum = 0.0
        sets_sum = 0.0
        for item in items:
            metrics = item.get("metrics") if isinstance(item, dict) else None
            if not isinstance(metrics, dict):
                continue
            ev = metrics.get("effort_avg")
            if ev is not None:
                effort_values.append(_safe_float(ev))
            iv = metrics.get("intensity_avg")
            if iv is not None:
                intensity_values.append(_safe_float(iv))
            volume_sum += _safe_float(metrics.get("volume_sum"))
            sets_sum += _safe_float(metrics.get("sets_count"))

        def _avg(values: list[float]) -> float:
            return sum(values) / len(values) if values else 0.0

        totals = {
            "effort_avg": _avg(effort_values),
            "intensity_avg": _avg(intensity_values),
            "volume_sum": volume_sum,
            "sets_count": sets_sum,
        }
        data["totals"] = totals
        return data

    async def _build_workouts_from_existing_mesocycle(self, mesocycle_id: int) -> list[dict[str, Any]]:
        stmt = (
            select(Mesocycle)
            .join(Mesocycle.calendar_plan)
            .options(
                selectinload(Mesocycle.microcycles)
                .selectinload(Microcycle.plan_workouts)
                .selectinload(PlanWorkout.exercises)
                .selectinload(PlanExercise.sets)
            )
            .where(
                Mesocycle.id == mesocycle_id,
                or_(CalendarPlan.user_id == self.user_id, CalendarPlan.is_public.is_(True)),
            )
        )
        res = await self.db.execute(stmt)
        src = res.scalars().first()
        if not src:
            return []
        out: list[dict[str, Any]] = []
        for mc in sorted(src.microcycles or [], key=lambda m: (m.order_index or 0, m.id)):
            for pw in sorted(mc.plan_workouts or [], key=lambda w: (w.order_index or 0, w.id)):
                workout_exercises: list[dict[str, Any]] = []
                for ex in sorted(pw.exercises or [], key=lambda e: (e.order_index or 0, e.id)):
                    sets: list[dict[str, Any]] = []
                    for s in sorted(ex.sets or [], key=lambda z: (z.order_index or 0, z.id)):
                        sets.append(
                            {
                                "exercise_id": int(ex.exercise_definition_id)
                                if ex.exercise_definition_id is not None
                                else None,
                                "intensity": s.intensity,
                                "effort": s.effort,
                                "volume": s.volume,
                                "working_weight": s.working_weight,
                            }
                        )
                    workout_exercises.append({"exercise_id": ex.exercise_definition_id, "sets": sets})
                if workout_exercises:
                    try:
                        dl = str(getattr(pw, "day_label", "")).strip() or None
                    except Exception:
                        dl = None
                    if not dl:
                        try:
                            idx = int(getattr(pw, "order_index", 0) or 0) + 1
                            dl = f"Day {idx}"
                        except Exception:
                            dl = "Day"
                    wname = f"{src.name}: {dl}"
                    out.append(
                        {
                            "name": wname,
                            "scheduled_for": None,
                            "plan_order_index": None,
                            "exercises": workout_exercises,
                        }
                    )
        return out
