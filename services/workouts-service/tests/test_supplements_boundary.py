"""Contract, readiness, and access-boundary tests for nutrition/supplements."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from workouts_service.main import app
from workouts_service.supplements import models as supplements_models
from workouts_service.supplements import routers as supplements_routers

REPO_ROOT = Path(__file__).resolve().parents[3]
GATEWAY_WORKOUTS_ROUTE_FILE = REPO_ROOT / "gateway" / "gateway_app" / "routes" / "workouts.py"


@pytest.fixture
def isolated_supplements_client():
    """Provide a TestClient with an isolated in-test DB session override for business-logic tests."""
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    supplements_models.SupplementsBase.metadata.create_all(test_engine)
    TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    def _override_get_db():
        db = TestSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[supplements_routers.get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.pop(supplements_routers.get_db, None)
        supplements_models.SupplementsBase.metadata.drop_all(test_engine)
        test_engine.dispose()


# --- 1. Gateway ↔ Workouts Route Alignment (OBS-12 / COMPAT) ---


def test_gateway_supplements_routes_match_workouts_service():
    """Verify gateway proxies all /supplements/* routes to /workouts/supplements/* and accepts string user_id."""
    source = GATEWAY_WORKOUTS_ROUTE_FILE.read_text(encoding="utf-8")
    tree = ast.parse(source)

    # Collect every workouts-service route (method, normalized path) mounted under /workouts/supplements
    service_routes: set[tuple[str, str]] = set()
    for route in app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", set()) or set()
        if path.startswith("/workouts/supplements"):
            normalized = re.sub(r"\{[^}]+\}", "{}", path)
            for method in methods:
                if method not in {"HEAD", "OPTIONS"}:
                    service_routes.add((method, normalized))

    assert service_routes, "Expected mounted /workouts/supplements routes on workouts_service.main.app"

    # Inspect every @workouts_router.<method>("/supplements/...") handler in gateway
    gateway_handlers = 0
    found_user_sessions_handler = False
    for node in tree.body:
        if not isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef):
            continue
        for dec in node.decorator_list:
            if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
                continue
            if not (isinstance(dec.func.value, ast.Name) and dec.func.value.id == "workouts_router"):
                continue
            if not dec.args or not isinstance(dec.args[0], ast.Constant) or not isinstance(dec.args[0].value, str):
                continue
            route_path = dec.args[0].value
            if not route_path.startswith("/supplements"):
                continue

            gateway_handlers += 1
            http_method = dec.func.attr.upper()
            func_source = ast.get_source_segment(source, node) or ""

            # Must target /workouts/supplements/..., never bare /supplements/...
            assert (
                "WORKOUTS_SERVICE_URL}/workouts/supplements" in func_source
            ), f"Gateway handler {node.name} does not forward to /workouts/supplements/..."
            assert (
                "WORKOUTS_SERVICE_URL}/supplements/" not in func_source
            ), f"Gateway handler {node.name} still targets unprefixed /supplements/..."

            expected_upstream = re.sub(r"\{[^}]+\}", "{}", f"/workouts{route_path}")
            assert (
                (http_method, expected_upstream) in service_routes
            ), f"Gateway {http_method} {route_path} -> {expected_upstream} has no match in workouts-service"

            if node.name == "get_sessions_by_user_id_gateway":
                found_user_sessions_handler = True
                user_arg = next((a for a in node.args.args if a.arg == "user_id"), None)
                assert user_arg is not None and user_arg.annotation is not None
                annotation_src = ast.get_source_segment(source, user_arg.annotation)
                assert (
                    annotation_src == "str"
                ), f"Expected get_sessions_by_user_id_gateway(user_id: str), got {annotation_src!r}"

    assert gateway_handlers >= 20, f"Expected all supplements gateway handlers, found {gateway_handlers}"
    assert found_user_sessions_handler, "get_sessions_by_user_id_gateway not found in gateway routes"


# --- 2. PostgreSQL-Only Storage & Explicit 503 Without SQLite Fallback (OBS-01 / READY) ---


def test_resolve_postgres_url_normalizes_and_rejects_non_postgres():
    """Verify PostgreSQL URL normalization and strict rejection of empty/SQLite URLs."""
    url, err = supplements_models._resolve_supplements_postgres_url(
        "postgresql+asyncpg://user:pass@localhost:5432/workouts"
    )
    assert err is None
    assert url == "postgresql://user:pass@localhost:5432/workouts"

    url, err = supplements_models._resolve_supplements_postgres_url("postgres://user:pass@localhost:5432/workouts")
    assert err is None
    assert url == "postgresql://user:pass@localhost:5432/workouts"

    for invalid_url in (None, "", "   ", "sqlite:///:memory:", "sqlite:///./local.db", "mysql://localhost/db"):
        resolved, reason = supplements_models._resolve_supplements_postgres_url(invalid_url)
        assert resolved is None, f"URL {invalid_url!r} must be rejected"
        assert reason is not None and len(reason) > 0


@pytest.mark.parametrize(
    "bad_url",
    [
        None,
        "",
        "sqlite:///:memory:",
        "postgresql://invalid:invalid@127.0.0.1:1/nonexistent",
    ],
)
def test_missing_sqlite_or_unreachable_db_returns_503_without_sqlite_fallback(bad_url):
    """Missing, SQLite, or unreachable PostgreSQL URL must never create SQLite and must return 503."""
    prev_engine = supplements_models.engine
    prev_session_local = supplements_models.SessionLocal
    prev_reason = supplements_models._db_unavailable_reason

    try:
        factory = supplements_models.init_supplements_db(bad_url)
        assert factory is None
        assert supplements_models.engine is None
        assert supplements_models.SessionLocal is None
        assert supplements_models.get_db_unavailable_reason() is not None

        with TestClient(app) as client:
            # Non-supplements capability remains healthy (READY isolation)
            health_resp = client.get("/health")
            assert health_resp.status_code == 200
            assert health_resp.json() == {"status": "ok"}

            # Supplements endpoints fail explicitly with 503
            food_resp = client.get("/workouts/supplements/food")
            assert food_resp.status_code == 503
            assert "PostgreSQL" in food_resp.json()["detail"]

            session_resp = client.get(
                "/workouts/supplements/session",
                headers={"X-User-Id": "actor-a"},
            )
            assert session_resp.status_code == 503
    finally:
        supplements_models.engine = prev_engine
        supplements_models.SessionLocal = prev_session_local
        supplements_models._db_unavailable_reason = prev_reason


def test_operational_error_during_query_returns_503():
    """Runtime PostgreSQL OperationalError in get_db() must translate to HTTP 503."""
    prev_session_local = supplements_models.SessionLocal

    broken_session = MagicMock()
    broken_session.query.side_effect = OperationalError("SELECT 1", {}, Exception("connection lost"))

    try:
        supplements_models.SessionLocal = lambda: broken_session
        with TestClient(app) as client:
            resp = client.get("/workouts/supplements/food")
            assert resp.status_code == 503
            assert "unavailable" in resp.json()["detail"].lower()
            broken_session.rollback.assert_called_once()
            broken_session.close.assert_called_once()
    finally:
        supplements_models.SessionLocal = prev_session_local


# --- 3. ACCESS: Personal Session Isolation & Anti-Spoofing (OBS-02) ---


def test_access_isolation_and_anti_spoofing(isolated_supplements_client: TestClient):
    """Actor A cannot spoof user_id or read/modify/delete Actor B's nutrition sessions."""
    client = isolated_supplements_client
    actor_a = "firebase-uid-actor-a"
    actor_b = "firebase-uid-actor-b"

    # Unauthenticated calls to session & catalog mutations must fail with 401
    assert client.get("/workouts/supplements/session").status_code == 401
    assert (
        client.post(
            "/workouts/supplements/food",
            json={
                "name": "Rice",
                "unit": "g",
                "dosage": 100,
                "calories": 130,
                "proteins": 2.7,
                "fats": 0.3,
                "carbs": 28,
                "weight_g": 100,
            },
        ).status_code
        == 401
    )

    # Actor A creates a session while attempting to spoof Actor B's user_id in payload
    create_a = client.post(
        "/workouts/supplements/session",
        headers={"X-User-Id": actor_a},
        json={
            "user_id": actor_b,
            "session_id": "sess-a-1",
            "date": "2026-11-15T08:30:00",
            "workout_id": 10,
            "applied_plan_workout_id": 20,
            "entries": [
                {
                    "name": "Oats",
                    "type": "food",
                    "unit": "g",
                    "dosage": 80,
                    "calories": 311,
                    "proteins": 13.5,
                    "fats": 5.5,
                    "carbs": 53,
                    "weight_g": 80,
                }
            ],
        },
    )
    assert create_a.status_code == 201, create_a.text
    body_a = create_a.json()
    assert body_a["user_id"] == actor_a
    # Snapshot extra fields survive round-trip
    assert body_a["entries"][0]["type"] == "food"
    assert body_a["entries"][0]["calories"] == 311
    assert body_a["entries"][0]["proteins"] == 13.5

    # Actor B creates a session without sending user_id at all (principal-derived)
    create_b = client.post(
        "/workouts/supplements/session",
        headers={"X-User-Id": actor_b},
        json={
            "session_id": "sess-b-1",
            "date": "2026-11-15T12:00:00",
            "workout_id": 77,
            "applied_plan_workout_id": 99,
            "entries": [
                {
                    "name": "Whey Isolate",
                    "type": "supplement",
                    "unit": "g",
                    "dosage": 30,
                    "calories": 120,
                    "proteins": 27,
                }
            ],
        },
    )
    assert create_b.status_code == 201, create_b.text
    assert create_b.json()["user_id"] == actor_b

    # GET /session returns only caller's own sessions
    list_a = client.get("/workouts/supplements/session", headers={"X-User-Id": actor_a})
    assert list_a.status_code == 200
    assert [s["session_id"] for s in list_a.json()] == ["sess-a-1"]

    # GET /session/user/{self} allowed; GET /session/user/{other} -> 403
    own_by_user = client.get(f"/workouts/supplements/session/user/{actor_a}", headers={"X-User-Id": actor_a})
    assert own_by_user.status_code == 200
    assert [s["session_id"] for s in own_by_user.json()] == ["sess-a-1"]

    foreign_by_user = client.get(f"/workouts/supplements/session/user/{actor_b}", headers={"X-User-Id": actor_a})
    assert foreign_by_user.status_code == 403

    # Direct read/update/delete/workout lookup of Actor B's session by Actor A -> 404
    assert client.get("/workouts/supplements/session/sess-b-1", headers={"X-User-Id": actor_a}).status_code == 404
    assert client.get("/workouts/supplements/session/workout/77", headers={"X-User-Id": actor_a}).status_code == 404
    assert (
        client.get("/workouts/supplements/session/applied-plan-workout/99", headers={"X-User-Id": actor_a}).status_code
        == 404
    )
    assert (
        client.put(
            "/workouts/supplements/session/sess-b-1",
            headers={"X-User-Id": actor_a},
            json={
                "session_id": "sess-b-1",
                "date": "2026-11-16T12:00:00",
                "entries": [{"name": "Hacked", "unit": "g", "dosage": 999}],
            },
        ).status_code
        == 404
    )
    assert client.delete("/workouts/supplements/session/sess-b-1", headers={"X-User-Id": actor_a}).status_code == 404

    # Actor B still sees their intact session by id, workout_id, and applied_plan_workout_id
    b_get = client.get("/workouts/supplements/session/sess-b-1", headers={"X-User-Id": actor_b})
    assert b_get.status_code == 200
    assert b_get.json()["entries"][0]["name"] == "Whey Isolate"
    assert client.get("/workouts/supplements/session/workout/77", headers={"X-User-Id": actor_b}).status_code == 200
    assert (
        client.get("/workouts/supplements/session/applied-plan-workout/99", headers={"X-User-Id": actor_b}).status_code
        == 200
    )


# --- 4. DATA: Shared Foods + Independent Personal Diets (DEC-20261112-shared-foods-personal-diets) ---


def test_shared_food_preserved_across_personal_session_edits_and_deletes(
    isolated_supplements_client: TestClient,
):
    """Updating or deleting a food entry in Actor A's session leaves Actor B's session and shared food intact."""
    client = isolated_supplements_client
    actor_a = "firebase-uid-diet-a"
    actor_b = "firebase-uid-diet-b"

    # Create a shared food item
    food_resp = client.post(
        "/workouts/supplements/food",
        headers={"X-User-Id": actor_a},
        json={
            "name": "Rolled Oats",
            "unit": "g",
            "dosage": 100.0,
            "calories": 389.0,
            "proteins": 16.9,
            "fats": 6.9,
            "carbs": 66.3,
            "weight_g": 100.0,
        },
    )
    assert food_resp.status_code == 201, food_resp.text
    food = food_resp.json()
    food_id = food["id"]

    # Both actors can read the shared food catalog item
    assert client.get(f"/workouts/supplements/food/{food_id}").status_code == 200

    # Both Actor A and Actor B add the shared food to their personal sessions with different dosages
    entry_a = {**food, "type": "food", "dosage": 100.0}
    entry_b = {**food, "type": "food", "dosage": 150.0}

    assert (
        client.post(
            "/workouts/supplements/session",
            headers={"X-User-Id": actor_a},
            json={
                "session_id": "diet-a-1",
                "date": "2026-11-15T09:00:00",
                "entries": [entry_a],
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/workouts/supplements/session",
            headers={"X-User-Id": actor_b},
            json={
                "session_id": "diet-b-1",
                "date": "2026-11-15T09:30:00",
                "entries": [entry_b],
            },
        ).status_code
        == 201
    )

    # Actor A modifies dosage in their session (100g -> 220g)
    update_a = client.put(
        "/workouts/supplements/session/diet-a-1",
        headers={"X-User-Id": actor_a},
        json={
            "session_id": "diet-a-1",
            "date": "2026-11-15T09:00:00",
            "entries": [{**food, "type": "food", "dosage": 220.0}],
        },
    )
    assert update_a.status_code == 200
    assert update_a.json()["entries"][0]["dosage"] == 220.0

    # Actor B's session and shared food remain completely unchanged
    b_after_update = client.get("/workouts/supplements/session/diet-b-1", headers={"X-User-Id": actor_b})
    assert b_after_update.status_code == 200
    assert b_after_update.json()["entries"][0]["dosage"] == 150.0
    assert b_after_update.json()["entries"][0]["calories"] == 389.0

    food_after_update = client.get(f"/workouts/supplements/food/{food_id}")
    assert food_after_update.status_code == 200
    assert food_after_update.json()["dosage"] == 100.0
    assert food_after_update.json()["calories"] == 389.0

    # Actor A deletes their session
    del_a = client.delete("/workouts/supplements/session/diet-a-1", headers={"X-User-Id": actor_a})
    assert del_a.status_code == 200
    assert del_a.json() == {"deleted": True}
    assert client.get("/workouts/supplements/session/diet-a-1", headers={"X-User-Id": actor_a}).status_code == 404

    # Actor B's session and shared food remain completely intact
    b_after_delete = client.get("/workouts/supplements/session/diet-b-1", headers={"X-User-Id": actor_b})
    assert b_after_delete.status_code == 200
    assert b_after_delete.json()["entries"][0]["dosage"] == 150.0

    food_after_delete = client.get(f"/workouts/supplements/food/{food_id}")
    assert food_after_delete.status_code == 200
    assert food_after_delete.json()["name"] == "Rolled Oats"
    assert food_after_delete.json()["dosage"] == 100.0
