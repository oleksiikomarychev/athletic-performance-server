# Design: Telegram Bot Integration with Main WorkoutApp REST API

## 1. API Client (`tg_bot/bot/services/api_client.py`)
- Reads `GATEWAY_BASE_URL` (default `http://localhost:8000`) and `INTERNAL_GATEWAY_SECRET` (optional in local dev, sent as `X-Internal-Secret` when set).
- Sends `X-User-Id: <resolved_user_id>` on every request.
- Endpoints mapped to existing `gateway` routes:
  - User Maxes: `GET /api/v1/user-max/user-max/`, `POST /api/v1/user-max/user-max/`
  - Plans: `GET /api/v1/plans/applied-plans/active`, `GET /api/v1/plans/calendar-plans/`, `POST /api/v1/plans/applied-plans/apply/{plan_id}`, `POST /api/v1/plans/applied-plans/{applied_plan_id}/cancel`
  - Workouts: `GET /api/v1/workouts/next`, `GET /api/v1/workouts/`, `POST /api/v1/workouts/{workout_id}/start`, `POST /api/v1/workouts/{workout_id}/finish`
- Raises `WorkoutApiUnavailableError` on transport/5xx errors and `WorkoutApiError` on 4xx responses.

## 2. Account Link Resolution (`tg_bot/bot/services/account_link.py`)
- `resolve_user_id(telegram_id: int) -> str`: checks explicit `/link <uid>` mapping (or `TG_USER_LINKS` JSON env), falls back to `f"tg:{telegram_id}"`.
- Command `/link <uid>` in `base.py` binds the user's Telegram ID to their Firebase/app UID so bot operations hit their exact main-app account.

## 3. Handler Refactor
- Replace all `async_session()` / SQLite queries in `maxes.py`, `plans.py`, `workout.py`, `export.py`, and `main.py` engine disposal with `get_api_client()` lifecycle management (`await close_api_client()` on shutdown).
