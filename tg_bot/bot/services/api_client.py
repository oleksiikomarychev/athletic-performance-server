from __future__ import annotations

import datetime
import os
from typing import Any

import httpx

DEFAULT_GATEWAY_BASE_URL = "http://localhost:8000"


class WorkoutApiError(Exception):
    """Raised when the WorkoutApp gateway returns a 4xx or unexpected API error."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        detail: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


class WorkoutApiUnavailableError(WorkoutApiError):
    """Raised when the WorkoutApp gateway is unreachable or returns a 5xx error."""


def _extract_error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        text = (response.text or "").strip()
        return text or f"HTTP {response.status_code}"

    if isinstance(payload, dict) and "detail" in payload:
        detail = payload["detail"]
        return detail if isinstance(detail, str) else str(detail)
    return str(payload)


class WorkoutApiClient:
    """Async HTTP client for the main WorkoutApp Gateway REST API."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        internal_secret: str | None = None,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        resolved_base = base_url if base_url is not None else os.getenv("GATEWAY_BASE_URL", DEFAULT_GATEWAY_BASE_URL)
        self.base_url = resolved_base.rstrip("/")

        if internal_secret is None:
            env_secret = (os.getenv("INTERNAL_GATEWAY_SECRET") or "").strip()
            self.internal_secret: str | None = env_secret or None
        else:
            cleaned_secret = internal_secret.strip()
            self.internal_secret = cleaned_secret or None

        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout,
            transport=transport,
        )

    async def __aenter__(self) -> WorkoutApiClient:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    def _build_headers(self, user_id: str) -> dict[str, str]:
        headers = {
            "X-User-Id": str(user_id),
            "Accept": "application/json",
        }
        if self.internal_secret:
            headers["X-Internal-Secret"] = self.internal_secret
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        user_id: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        allow_404: bool = False,
    ) -> Any:
        try:
            response = await self._client.request(
                method=method,
                url=path,
                headers=self._build_headers(user_id),
                params=params,
                json=json_body,
            )
        except httpx.HTTPError as exc:
            raise WorkoutApiUnavailableError(
                f"Gateway request failed: {exc}",
                status_code=None,
                detail=str(exc),
            ) from exc

        if response.status_code == 404 and allow_404:
            return None

        if response.status_code >= 500:
            detail = _extract_error_detail(response)
            raise WorkoutApiUnavailableError(
                f"Gateway service unavailable ({response.status_code}): {detail}",
                status_code=response.status_code,
                detail=detail,
            )

        if response.status_code >= 400:
            detail = _extract_error_detail(response)
            raise WorkoutApiError(
                f"Gateway request rejected ({response.status_code}): {detail}",
                status_code=response.status_code,
                detail=detail,
            )

        if response.status_code == 204 or not response.content:
            return None

        try:
            return response.json()
        except ValueError as exc:
            raise WorkoutApiUnavailableError(
                "Gateway returned invalid JSON response",
                status_code=response.status_code,
                detail=response.text[:200],
            ) from exc

    # --- User Maxes (/api/v1/user-max/...) ---

    async def get_user_maxes(
        self,
        user_id: str,
        *,
        exercise_id: int | None = None,
        skip: int = 0,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"skip": skip, "limit": limit}
        if exercise_id is not None:
            params["exercise_id"] = exercise_id
        data = await self._request(
            "GET",
            "/api/v1/user-max/",
            user_id=user_id,
            params=params,
        )
        return data if isinstance(data, list) else []

    async def create_user_max(
        self,
        user_id: str,
        *,
        exercise_id: int,
        max_weight: float,
        rep_max: int = 1,
        date: datetime.date | str | None = None,
        true_1rm: float | None = None,
        verified_1rm: float | None = None,
        source: str | None = "tg_bot",
    ) -> dict[str, Any]:
        if date is None:
            date_str = datetime.date.today().isoformat()
        elif isinstance(date, datetime.date):
            date_str = date.isoformat()
        else:
            date_str = str(date)

        payload: dict[str, Any] = {
            "exercise_id": int(exercise_id),
            "max_weight": float(max_weight),
            "rep_max": int(rep_max),
            "date": date_str,
            "true_1rm": float(true_1rm) if true_1rm is not None else float(max_weight),
        }
        if verified_1rm is not None:
            payload["verified_1rm"] = float(verified_1rm)
        if source is not None:
            payload["source"] = source

        data = await self._request(
            "POST",
            "/api/v1/user-max/",
            user_id=user_id,
            json_body=payload,
        )
        return data if isinstance(data, dict) else {}

    # --- Plans (/api/v1/plans/...) ---

    async def get_active_applied_plan(self, user_id: str) -> dict[str, Any] | None:
        data = await self._request(
            "GET",
            "/api/v1/plans/applied-plans/active",
            user_id=user_id,
            allow_404=True,
        )
        return data if isinstance(data, dict) else None

    async def list_calendar_plans(
        self,
        user_id: str,
        *,
        roots_only: bool = True,
    ) -> list[dict[str, Any]]:
        data = await self._request(
            "GET",
            "/api/v1/plans/calendar-plans/",
            user_id=user_id,
            params={"roots_only": str(roots_only).lower()},
        )
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data["items"]
        return []

    async def apply_calendar_plan(
        self,
        user_id: str,
        plan_id: int,
        *,
        user_max_ids: list[int],
        compute_weights: bool = True,
        rounding_step: float = 2.5,
        rounding_mode: str = "nearest",
        generate_workouts: bool = True,
        start_date: str | None = None,
        replace_active: bool = False,
    ) -> dict[str, Any]:
        if not user_max_ids:
            raise ValueError("user_max_ids must contain at least one UserMax ID")

        params: dict[str, Any] = {
            "user_max_ids": ",".join(str(int(mid)) for mid in user_max_ids),
            "replace_active": str(replace_active).lower(),
        }
        body: dict[str, Any] = {
            "compute_weights": compute_weights,
            "rounding_step": rounding_step,
            "rounding_mode": rounding_mode,
            "generate_workouts": generate_workouts,
        }
        if start_date is not None:
            body["start_date"] = start_date

        data = await self._request(
            "POST",
            f"/api/v1/plans/applied-plans/apply/{int(plan_id)}",
            user_id=user_id,
            params=params,
            json_body=body,
        )
        return data if isinstance(data, dict) else {}

    async def cancel_applied_plan(
        self,
        user_id: str,
        applied_plan_id: int,
        *,
        dropout_reason: str | None = None,
    ) -> dict[str, Any]:
        data = await self._request(
            "POST",
            f"/api/v1/plans/applied-plans/{int(applied_plan_id)}/cancel",
            user_id=user_id,
            json_body={"dropout_reason": dropout_reason},
        )
        return data if isinstance(data, dict) else {}

    # --- Workouts (/api/v1/workouts/...) ---

    async def get_next_workout(self, user_id: str) -> dict[str, Any] | None:
        data = await self._request(
            "GET",
            "/api/v1/workouts/generated/next",
            user_id=user_id,
            allow_404=True,
        )
        return data if isinstance(data, dict) else None

    async def list_workouts(
        self,
        user_id: str,
        *,
        skip: int = 0,
        limit: int = 100,
        applied_plan_id: int | None = None,
        workout_type: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"skip": skip, "limit": limit}
        if applied_plan_id is not None:
            params["applied_plan_id"] = applied_plan_id
        if workout_type is not None:
            params["type"] = workout_type
        data = await self._request(
            "GET",
            "/api/v1/workouts/",
            user_id=user_id,
            params=params,
        )
        return data if isinstance(data, list) else []

    async def start_workout(self, user_id: str, workout_id: int) -> dict[str, Any]:
        data = await self._request(
            "POST",
            f"/api/v1/workouts/{int(workout_id)}/start",
            user_id=user_id,
        )
        return data if isinstance(data, dict) else {}

    async def finish_workout(self, user_id: str, workout_id: int) -> dict[str, Any]:
        data = await self._request(
            "POST",
            f"/api/v1/workouts/{int(workout_id)}/finish",
            user_id=user_id,
        )
        return data if isinstance(data, dict) else {}

    # --- Export ---

    async def export_user_snapshot(self, user_id: str) -> dict[str, Any]:
        maxes = await self.get_user_maxes(user_id)
        active_plan = await self.get_active_applied_plan(user_id)
        workouts = await self.list_workouts(user_id)
        return {
            "user_id": user_id,
            "exported_at": datetime.datetime.now(datetime.UTC).isoformat(),
            "active_plan": active_plan,
            "maxes": maxes,
            "workouts": workouts,
        }


_api_client: WorkoutApiClient | None = None


def get_api_client() -> WorkoutApiClient:
    global _api_client
    if _api_client is None:
        _api_client = WorkoutApiClient()
    return _api_client


def set_api_client(client: WorkoutApiClient | None) -> None:
    global _api_client
    _api_client = client


async def close_api_client() -> None:
    global _api_client
    if _api_client is not None:
        client = _api_client
        _api_client = None
        await client.aclose()
