from __future__ import annotations

import datetime
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import main as bot_main
import pytest
from aiogram.types import BufferedInputFile
from bot.handlers import base as base_handlers
from bot.handlers import export as export_handlers
from bot.handlers import maxes as maxes_handlers
from bot.handlers import plans as plans_handlers
from bot.handlers import workout as workout_handlers
from bot.services.account_link import (
    AccountLinkStore,
    clear_links,
    link_user,
    resolve_user_id,
)
from bot.services.api_client import (
    WorkoutApiClient,
    WorkoutApiError,
    WorkoutApiUnavailableError,
    close_api_client,
    set_api_client,
)


@pytest.fixture(autouse=True)
def _reset_bot_state(monkeypatch: pytest.MonkeyPatch):
    clear_links()
    monkeypatch.delenv("TG_USER_LINKS", raising=False)

    def _forbid_sqlite(*args, **kwargs):
        raise AssertionError("SQLite must not be accessed by tg_bot")

    monkeypatch.setattr(sqlite3, "connect", _forbid_sqlite)
    yield
    clear_links()
    set_api_client(None)


def _make_message(
    *,
    user_id: int = 12345,
    full_name: str = "Test Athlete",
    text: str = "",
) -> SimpleNamespace:
    return SimpleNamespace(
        from_user=SimpleNamespace(id=user_id, full_name=full_name),
        text=text,
        html_text=text,
        answer=AsyncMock(),
        answer_document=AsyncMock(),
        edit_text=AsyncMock(),
    )


def _make_callback(
    *,
    data: str,
    user_id: int = 12345,
    message_text: str = "Workout body",
) -> SimpleNamespace:
    msg = _make_message(user_id=user_id, text=message_text)
    return SimpleNamespace(
        from_user=SimpleNamespace(id=user_id, full_name="Test Athlete"),
        data=data,
        message=msg,
        answer=AsyncMock(),
    )


def _make_state(initial_data: dict | None = None) -> SimpleNamespace:
    store = dict(initial_data or {})

    async def _get_data():
        return dict(store)

    async def _update_data(**kwargs):
        store.update(kwargs)

    async def _clear():
        store.clear()

    return SimpleNamespace(
        get_data=AsyncMock(side_effect=_get_data),
        update_data=AsyncMock(side_effect=_update_data),
        set_state=AsyncMock(),
        clear=AsyncMock(side_effect=_clear),
    )


# ---------------------------------------------------------------------------
# 1. AccountLinkStore & /link tests
# ---------------------------------------------------------------------------


def test_account_link_default_env_and_runtime_precedence(monkeypatch: pytest.MonkeyPatch):
    store = AccountLinkStore()
    assert store.resolve_user_id(12345) == "tg:12345"

    monkeypatch.setenv("TG_USER_LINKS", json.dumps({"12345": "env_uid_1", "tg:67890": "env_uid_2"}))
    assert store.resolve_user_id(12345) == "env_uid_1"
    assert store.resolve_user_id(67890) == "env_uid_2"
    assert store.resolve_user_id(99999) == "tg:99999"

    store.link_user(12345, "runtime_uid_alpha")
    assert store.resolve_user_id(12345) == "runtime_uid_alpha"

    assert store.unlink_user(12345) is True
    assert store.resolve_user_id(12345) == "env_uid_1"

    store.link_user(12345, "runtime_uid_beta")
    store.clear_links()
    assert store.resolve_user_id(12345) == "env_uid_1"


@pytest.mark.asyncio
async def test_link_and_start_commands():
    msg_start = _make_message(user_id=12345, text="/start")
    await base_handlers.command_start_handler(msg_start)
    start_reply = msg_start.answer.await_args.args[0]
    assert "/link" in start_reply
    assert "tg:12345" in start_reply

    msg_link = _make_message(user_id=12345, text="/link uid_alpha")
    await base_handlers.command_link_handler(msg_link)
    assert resolve_user_id(12345) == "uid_alpha"
    assert "uid_alpha" in msg_link.answer.await_args.args[0]

    msg_invalid = _make_message(user_id=12345, text="/link bad uid with spaces")
    await base_handlers.command_link_handler(msg_invalid)
    assert resolve_user_id(12345) == "uid_alpha"
    assert "Некоректний UID" in msg_invalid.answer.await_args.args[0]

    msg_unlink = _make_message(user_id=12345, text="/link unlink")
    await base_handlers.command_link_handler(msg_unlink)
    assert resolve_user_id(12345) == "tg:12345"


# ---------------------------------------------------------------------------
# 2. WorkoutApiClient tests with httpx.MockTransport
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_api_client_headers_and_all_gateway_routes():
    recorded: list[tuple[str, str, dict[str, str], dict[str, str], object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append(
            (
                request.method,
                request.url.path,
                dict(request.url.params),
                dict(request.headers),
                body,
            )
        )
        path = request.url.path
        if request.method == "GET" and path == "/api/v1/user-max/":
            return httpx.Response(
                200, json=[{"id": 10, "exercise_id": 35, "max_weight": 140.0, "rep_max": 1, "true_1rm": 140.0}]
            )
        if request.method == "POST" and path == "/api/v1/user-max/":
            return httpx.Response(201, json={"id": 11, **(body or {})})
        if request.method == "GET" and path == "/api/v1/plans/applied-plans/active":
            return httpx.Response(
                200, json={"id": 5, "calendar_plan_id": 2, "calendar_plan": {"id": 2, "name": "Strength 4w"}}
            )
        if request.method == "GET" and path == "/api/v1/plans/calendar-plans/":
            return httpx.Response(200, json=[{"id": 2, "name": "Strength 4w", "duration_weeks": 4}])
        if request.method == "POST" and path == "/api/v1/plans/applied-plans/apply/2":
            return httpx.Response(200, json={"id": 5, "calendar_plan_id": 2, "is_active": True})
        if request.method == "POST" and path == "/api/v1/plans/applied-plans/5/cancel":
            return httpx.Response(200, json={"id": 5, "is_active": False})
        if request.method == "GET" and path == "/api/v1/workouts/generated/next":
            return httpx.Response(200, json={"id": 77, "name": "Day 1", "exercise_instances": []})
        if request.method == "GET" and path == "/api/v1/workouts/":
            return httpx.Response(200, json=[{"id": 77, "name": "Day 1", "status": "scheduled"}])
        if request.method == "POST" and path == "/api/v1/workouts/77/start":
            return httpx.Response(200, json={"id": 77, "status": "in_progress"})
        if request.method == "POST" and path == "/api/v1/workouts/77/finish":
            return httpx.Response(200, json={"id": 77, "status": "completed"})
        return httpx.Response(404, json={"detail": "Not found"})

    client = WorkoutApiClient(
        base_url="http://gateway.test",
        internal_secret="super-secret",
        transport=httpx.MockTransport(handler),
    )

    try:
        maxes = await client.get_user_maxes("uid_alpha")
        assert len(maxes) == 1

        created = await client.create_user_max(
            "uid_alpha",
            exercise_id=15,
            max_weight=105.0,
            rep_max=1,
            date=datetime.date(2026, 12, 13),
        )
        assert created["id"] == 11
        assert created["exercise_id"] == 15

        active = await client.get_active_applied_plan("uid_alpha")
        assert active is not None and active["id"] == 5

        plans = await client.list_calendar_plans("uid_alpha")
        assert len(plans) == 1 and plans[0]["id"] == 2

        applied = await client.apply_calendar_plan("uid_alpha", 2, user_max_ids=[10, 11])
        assert applied["id"] == 5

        cancelled = await client.cancel_applied_plan("uid_alpha", 5, dropout_reason="testing")
        assert cancelled["is_active"] is False

        next_w = await client.get_next_workout("uid_alpha")
        assert next_w is not None and next_w["id"] == 77

        workouts = await client.list_workouts("uid_alpha")
        assert len(workouts) == 1

        started = await client.start_workout("uid_alpha", 77)
        assert started["status"] == "in_progress"

        finished = await client.finish_workout("uid_alpha", 77)
        assert finished["status"] == "completed"

        snapshot = await client.export_user_snapshot("uid_alpha")
        assert snapshot["user_id"] == "uid_alpha"
        assert len(snapshot["maxes"]) == 1
        assert snapshot["active_plan"]["id"] == 5
        assert len(snapshot["workouts"]) == 1
    finally:
        await client.aclose()

    # Verify headers on every single request
    assert len(recorded) == 13
    for _, _, _, headers, _ in recorded:
        assert headers["x-user-id"] == "uid_alpha"
        assert headers["x-internal-secret"] == "super-secret"

    # Verify apply_calendar_plan query params & compute body
    apply_call = next(r for r in recorded if r[1] == "/api/v1/plans/applied-plans/apply/2")
    assert apply_call[2]["user_max_ids"] == "10,11"
    assert apply_call[4]["compute_weights"] is True
    assert apply_call[4]["rounding_step"] == 2.5

    # Verify cancel_applied_plan payload
    cancel_call = next(r for r in recorded if r[1] == "/api/v1/plans/applied-plans/5/cancel")
    assert cancel_call[4] == {"dropout_reason": "testing"}


@pytest.mark.asyncio
async def test_api_client_error_classification_and_optional_secret():
    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        if request.url.path == "/api/v1/user-max/":
            return httpx.Response(503, json={"detail": "Service down"})
        if request.url.path == "/api/v1/plans/calendar-plans/":
            return httpx.Response(422, json={"detail": "Validation failed"})
        return httpx.Response(404, json={"detail": "Not found"})

    client = WorkoutApiClient(
        base_url="http://gateway.test",
        internal_secret="",
        transport=httpx.MockTransport(handler),
    )

    try:
        with pytest.raises(WorkoutApiUnavailableError) as exc_503:
            await client.get_user_maxes("tg:1")
        assert exc_503.value.status_code == 503
        assert "x-internal-secret" not in seen_headers[-1]

        with pytest.raises(WorkoutApiError) as exc_422:
            await client.list_calendar_plans("tg:1")
        assert not isinstance(exc_422.value, WorkoutApiUnavailableError)
        assert exc_422.value.status_code == 422

        assert await client.get_active_applied_plan("tg:1") is None
        assert await client.get_next_workout("tg:1") is None
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# 3. Handler flow tests (/maxes, /add_max, /plans, /workout, /export)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_maxes_and_add_max_handlers_use_gateway_only():
    link_user(12345, "uid_alpha")
    stored_maxes = [
        {
            "id": 1,
            "exercise_id": 35,
            "exercise_name": "Barbell Back Squat",
            "max_weight": 150.0,
            "rep_max": 1,
            "true_1rm": 150.0,
            "date": "2026-12-13",
        }
    ]
    seen_requests: list[tuple[str, str, str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(
            (
                request.method,
                request.url.path,
                request.headers.get("x-user-id", ""),
                request.headers.get("x-internal-secret"),
            )
        )
        if request.method == "GET" and request.url.path == "/api/v1/user-max/":
            return httpx.Response(200, json=stored_maxes)
        if request.method == "POST" and request.url.path == "/api/v1/user-max/":
            body = json.loads(request.content.decode("utf-8"))
            created = {"id": 2, **body}
            stored_maxes.append(created)
            return httpx.Response(201, json=created)
        return httpx.Response(404)

    api = WorkoutApiClient(
        base_url="http://gateway.test",
        internal_secret="bot-secret",
        transport=httpx.MockTransport(handler),
    )
    set_api_client(api)

    try:
        # /maxes
        msg = _make_message(user_id=12345, text="/maxes")
        await maxes_handlers.command_maxes_handler(msg)
        reply = msg.answer.await_args.args[0]
        assert "Присідання" in reply
        assert "150.0 кг" in reply

        # /add_max -> process_weight
        state = _make_state({"exercise_id": 15, "exercise_name": "Barbell Bench Press", "exercise_ua": "Жим лежачи"})
        weight_msg = _make_message(user_id=12345, text="102,5")
        await maxes_handlers.process_weight(weight_msg, state)
        state.clear.assert_awaited_once()
        assert "102.5 кг" in weight_msg.answer.await_args.args[0]
        assert len(stored_maxes) == 2

        assert seen_requests == [
            ("GET", "/api/v1/user-max/", "uid_alpha", "bot-secret"),
            ("POST", "/api/v1/user-max/", "uid_alpha", "bot-secret"),
        ]

        # /multi_maxes
        multi_msg = _make_message(user_id=12345, text="/multi_maxes Присідання: 155, Жим лежачи: 105")
        await maxes_handlers.command_multi_maxes(multi_msg)
        assert "успішно оновлено" in multi_msg.answer.await_args.args[0]
        assert len(stored_maxes) == 4
    finally:
        await close_api_client()


@pytest.mark.asyncio
async def test_plans_handlers_active_list_apply_and_drop():
    active_state: dict[str, dict | None] = {"active": None}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == "/api/v1/plans/applied-plans/active":
            if active_state["active"] is None:
                return httpx.Response(404, json={"detail": "No active plan"})
            return httpx.Response(200, json=active_state["active"])
        if request.method == "GET" and path == "/api/v1/plans/calendar-plans/":
            return httpx.Response(
                200,
                json=[{"id": 9, "name": "Powerbuilding 6w", "duration_weeks": 6, "primary_goal": "strength"}],
            )
        if request.method == "GET" and path == "/api/v1/user-max/":
            return httpx.Response(200, json=[{"id": 101, "exercise_id": 35, "max_weight": 140.0, "rep_max": 1}])
        if request.method == "POST" and path == "/api/v1/plans/applied-plans/apply/9":
            assert request.url.params["user_max_ids"] == "101"
            active_state["active"] = {
                "id": 55,
                "calendar_plan_id": 9,
                "start_date": "2026-12-13T00:00:00",
                "end_date": "2027-01-24T00:00:00",
                "calendar_plan": {"id": 9, "name": "Powerbuilding 6w"},
            }
            return httpx.Response(200, json=active_state["active"])
        if request.method == "POST" and path == "/api/v1/plans/applied-plans/55/cancel":
            active_state["active"] = None
            return httpx.Response(200, json={"id": 55, "is_active": False})
        return httpx.Response(404)

    set_api_client(WorkoutApiClient(base_url="http://gateway.test", transport=httpx.MockTransport(handler)))

    try:
        # No active plan -> lists calendar plans
        msg_list = _make_message(user_id=777, text="/plans")
        await plans_handlers.command_plans_handler(msg_list)
        assert "Powerbuilding 6w" in msg_list.answer.await_args.args[0]

        # Apply plan callback
        cb_apply = _make_callback(data="apply_plan_9", user_id=777)
        await plans_handlers.callback_apply_plan(cb_apply)
        assert "успішно застосовано" in cb_apply.message.edit_text.await_args.args[0]

        # Now /plans displays active plan
        msg_active = _make_message(user_id=777, text="/plans")
        await plans_handlers.command_plans_handler(msg_active)
        active_reply = msg_active.answer.await_args.args[0]
        assert "Powerbuilding 6w" in active_reply
        assert "2026-12-13" in active_reply

        # Drop active plan callback
        cb_drop = _make_callback(data="drop_plan:55", user_id=777)
        await plans_handlers.callback_drop_plan(cb_drop)
        assert "успішно відмовилися" in cb_drop.message.edit_text.await_args.args[0]
    finally:
        await close_api_client()


@pytest.mark.asyncio
async def test_workout_and_export_handlers():
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        path = request.url.path
        if request.method == "GET" and path == "/api/v1/workouts/generated/next":
            return httpx.Response(
                200,
                json={
                    "id": 301,
                    "name": "Week 1: Day 1",
                    "status": "scheduled",
                    "exercise_instances": [
                        {
                            "id": 1,
                            "exercise_list_id": 35,
                            "sets": [{"id": 1, "volume": 5, "effort": 8, "working_weight": 120.0}],
                        }
                    ],
                },
            )
        if request.method == "POST" and path == "/api/v1/workouts/301/start":
            return httpx.Response(200, json={"id": 301, "status": "in_progress"})
        if request.method == "POST" and path == "/api/v1/workouts/301/finish":
            return httpx.Response(200, json={"id": 301, "status": "completed"})
        if request.method == "GET" and path == "/api/v1/user-max/":
            return httpx.Response(200, json=[{"id": 1, "exercise_id": 35, "max_weight": 150.0, "rep_max": 1}])
        if request.method == "GET" and path == "/api/v1/plans/applied-plans/active":
            return httpx.Response(200, json={"id": 55, "calendar_plan": {"id": 9, "name": "Powerbuilding 6w"}})
        if request.method == "GET" and path == "/api/v1/workouts/":
            return httpx.Response(200, json=[{"id": 301, "name": "Week 1: Day 1", "status": "completed"}])
        return httpx.Response(404)

    set_api_client(WorkoutApiClient(base_url="http://gateway.test", transport=httpx.MockTransport(handler)))

    try:
        # /workout
        msg_w = _make_message(user_id=505, text="/workout")
        await workout_handlers.command_workout_handler(msg_w, _make_state())
        w_text = msg_w.answer.await_args.args[0]
        assert "Week 1: Day 1" in w_text
        assert "Присідання" in w_text
        assert "120.0 кг" in w_text

        # Start workout callback
        cb_start = _make_callback(data="start_workout:301", user_id=505, message_text=w_text)
        await workout_handlers.start_workout_callback(cb_start, _make_state())
        assert "розпочато" in cb_start.message.edit_text.await_args.args[0]

        # Finish workout callback
        cb_finish = _make_callback(data="finish_workout:301", user_id=505, message_text=w_text)
        await workout_handlers.finish_workout_callback(cb_finish, _make_state())
        assert "завершено" in cb_finish.message.edit_text.await_args.args[0]

        # /export
        msg_exp = _make_message(user_id=505, text="/export")
        await export_handlers.command_export_handler(msg_exp)
        doc = msg_exp.answer_document.await_args.kwargs["document"]
        assert isinstance(doc, BufferedInputFile)
        assert doc.filename == "workout_data.json"
        exported = json.loads(doc.data.decode("utf-8"))
        assert exported["user_id"] == "tg:505"
        assert exported["maxes"][0]["max_weight"] == 150.0
        assert exported["active_plan"]["id"] == 55
        assert exported["workouts"][0]["id"] == 301
    finally:
        await close_api_client()


# ---------------------------------------------------------------------------
# 4. Gateway unavailability handling (503 & connection error)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_mode", ["503", "connect_error"])
async def test_handlers_surface_explicit_unavailability_error_without_sqlite(failure_mode: str):
    def failing_handler(request: httpx.Request) -> httpx.Response:
        if failure_mode == "connect_error":
            raise httpx.ConnectError("Connection refused", request=request)
        return httpx.Response(503, json={"detail": "Gateway unavailable"})

    set_api_client(WorkoutApiClient(base_url="http://gateway.test", transport=httpx.MockTransport(failing_handler)))

    try:
        # /maxes
        msg_maxes = _make_message(user_id=12345, text="/maxes")
        await maxes_handlers.command_maxes_handler(msg_maxes)
        assert "тимчасово недоступний" in msg_maxes.answer.await_args.args[0]

        # /add_max (process_weight)
        state = _make_state({"exercise_id": 35, "exercise_name": "Barbell Back Squat", "exercise_ua": "Присідання"})
        msg_weight = _make_message(user_id=12345, text="140")
        await maxes_handlers.process_weight(msg_weight, state)
        assert "тимчасово недоступний" in msg_weight.answer.await_args.args[0]
        state.clear.assert_not_awaited()

        # /plans
        msg_plans = _make_message(user_id=12345, text="/plans")
        await plans_handlers.command_plans_handler(msg_plans)
        assert "тимчасово недоступний" in msg_plans.answer.await_args.args[0]

        # /workout
        msg_workout = _make_message(user_id=12345, text="/workout")
        await workout_handlers.command_workout_handler(msg_workout, _make_state())
        assert "тимчасово недоступний" in msg_workout.answer.await_args.args[0]

        # /export
        msg_export = _make_message(user_id=12345, text="/export")
        await export_handlers.command_export_handler(msg_export)
        assert "тимчасово недоступний" in msg_export.answer.await_args.args[0]
        msg_export.answer_document.assert_not_awaited()
    finally:
        await close_api_client()


@pytest.mark.asyncio
async def test_main_on_shutdown_closes_api_client():
    closed = {"flag": False}

    class _DummyClient(WorkoutApiClient):
        async def aclose(self) -> None:
            closed["flag"] = True
            await super().aclose()

    set_api_client(
        _DummyClient(
            base_url="http://gateway.test",
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json={})),
        )
    )
    await bot_main.on_shutdown(SimpleNamespace())
    assert closed["flag"] is True
