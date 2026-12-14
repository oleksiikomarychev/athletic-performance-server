"""Tests for unified nutrition targets, daily overview, gateway alignment, and PostgreSQL migration."""

from __future__ import annotations

import ast
import os
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from workouts_service.main import app
from workouts_service.supplements import models as supplements_models
from workouts_service.supplements import routers as supplements_routers
from workouts_service.supplements.migrate_supplements_pg import migrate_supplements_pg

REPO_ROOT = Path(__file__).resolve().parents[3]
GATEWAY_WORKOUTS_ROUTE_FILE = REPO_ROOT / "gateway" / "gateway_app" / "routes" / "workouts.py"
LIVE_PG_URL = os.getenv("TEST_SUPPLEMENTS_PG_URL", "postgresql://localhost/workout_supplements")


@pytest.fixture
def isolated_supplements_client():
    """Provide a TestClient with an isolated in-test DB override for fast unit/contract tests."""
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


def test_target_upsert_read_and_actor_isolation(isolated_supplements_client: TestClient):
    """ACCESS: Personal nutrition targets require auth and are strictly isolated per principal."""
    client = isolated_supplements_client
    actor_a = "firebase-uid-nutrition-a"
    actor_b = "firebase-uid-nutrition-b"

    # Unauthenticated access must fail with 401
    assert client.get("/workouts/supplements/target").status_code == 401
    assert (
        client.put(
            "/workouts/supplements/target",
            json={"daily_calories": 2200, "daily_proteins_g": 160, "daily_fats_g": 65, "daily_carbs_g": 240},
        ).status_code
        == 401
    )

    # Initially no target set
    initial_a = client.get("/workouts/supplements/target", headers={"X-User-Id": actor_a})
    assert initial_a.status_code == 200
    assert initial_a.json() is None

    # Actor A creates target
    put_a = client.put(
        "/workouts/supplements/target",
        headers={"X-User-Id": actor_a},
        json={
            "daily_calories": 2400,
            "daily_proteins_g": 180,
            "daily_fats_g": 70,
            "daily_carbs_g": 260,
            "source_plan_id": 15,
            "notes": "Hypertrophy surplus",
        },
    )
    assert put_a.status_code == 200, put_a.text
    body_a = put_a.json()
    assert body_a["user_id"] == actor_a
    assert body_a["daily_calories"] == 2400
    assert body_a["daily_proteins_g"] == 180
    assert body_a["daily_fats_g"] == 70
    assert body_a["daily_carbs_g"] == 260
    assert body_a["source_plan_id"] == 15
    assert body_a["notes"] == "Hypertrophy surplus"
    assert body_a["updated_at"]

    # Actor A updates target in place (same row id)
    put_a2 = client.put(
        "/workouts/supplements/target",
        headers={"X-User-Id": actor_a},
        json={
            "daily_calories": 2550,
            "daily_proteins_g": 190,
            "daily_fats_g": 75,
            "daily_carbs_g": 280,
            "source_plan_id": 15,
            "notes": "Adjusted",
        },
    )
    assert put_a2.status_code == 200
    assert put_a2.json()["id"] == body_a["id"]
    assert put_a2.json()["daily_calories"] == 2550

    # Actor B cannot see Actor A's target
    get_b = client.get("/workouts/supplements/target", headers={"X-User-Id": actor_b})
    assert get_b.status_code == 200
    assert get_b.json() is None


def test_daily_overview_totals_remaining_and_isolation(isolated_supplements_client: TestClient):
    """DATA + ACCESS: Overview aggregates caller's day sessions, computes remaining macros, isolates actors."""
    client = isolated_supplements_client
    actor_a = "firebase-uid-overview-a"
    actor_b = "firebase-uid-overview-b"

    # Unauthenticated overview fails with 401
    assert client.get("/workouts/supplements/overview?date=2026-12-13").status_code == 401

    # Invalid date returns 422
    assert (
        client.get("/workouts/supplements/overview?date=13-12-2026", headers={"X-User-Id": actor_a}).status_code == 422
    )

    # Actor A sets target: 2400 kcal, 180P, 70F, 260C
    assert (
        client.put(
            "/workouts/supplements/target",
            headers={"X-User-Id": actor_a},
            json={
                "daily_calories": 2400,
                "daily_proteins_g": 180,
                "daily_fats_g": 70,
                "daily_carbs_g": 260,
            },
        ).status_code
        == 200
    )

    # Actor A logs two sessions on 2026-12-13 totaling 800 kcal, 60g P, 20g F, 95g C
    # Includes both plural ('proteins'/'fats') and singular ('protein'/'fat') entry keys
    assert (
        client.post(
            "/workouts/supplements/session",
            headers={"X-User-Id": actor_a},
            json={
                "session_id": "ov-a-1",
                "date": "2026-12-13T08:00:00",
                "entries": [
                    {
                        "name": "Oats",
                        "unit": "g",
                        "dosage": 100,
                        "calories": 500,
                        "proteins": 35,
                        "fats": 12,
                        "carbs": 65,
                    }
                ],
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/workouts/supplements/session",
            headers={"X-User-Id": actor_a},
            json={
                "session_id": "ov-a-2",
                "date": "2026-12-13T13:30:00",
                "entries": [
                    {
                        "name": "Chicken Bowl",
                        "unit": "g",
                        "dosage": 200,
                        "calories": 300,
                        "protein": 25,
                        "fat": 8,
                        "carbs": 30,
                    }
                ],
            },
        ).status_code
        == 201
    )

    # Session on a different date must NOT be included in 2026-12-13 overview
    assert (
        client.post(
            "/workouts/supplements/session",
            headers={"X-User-Id": actor_a},
            json={
                "session_id": "ov-a-prev",
                "date": "2026-12-12T20:00:00",
                "entries": [
                    {
                        "name": "Dinner",
                        "unit": "g",
                        "dosage": 300,
                        "calories": 900,
                        "proteins": 50,
                        "fats": 30,
                        "carbs": 100,
                    }
                ],
            },
        ).status_code
        == 201
    )

    ov_a = client.get("/workouts/supplements/overview?date=2026-12-13", headers={"X-User-Id": actor_a})
    assert ov_a.status_code == 200, ov_a.text
    data_a = ov_a.json()
    assert data_a["date"] == "2026-12-13"
    assert data_a["target"]["daily_calories"] == 2400
    assert data_a["actual_totals"] == {
        "calories": 800.0,
        "proteins_g": 60.0,
        "fats_g": 20.0,
        "carbs_g": 95.0,
        "entries_count": 2,
    }
    assert data_a["remaining"] == {
        "calories": 1600.0,
        "proteins_g": 120.0,
        "fats_g": 50.0,
        "carbs_g": 165.0,
        "entries_count": 0,
    }
    assert [s["session_id"] for s in data_a["sessions"]] == ["ov-a-1", "ov-a-2"]

    # Signed overage check: if intake exceeds target, remaining goes negative
    assert (
        client.post(
            "/workouts/supplements/session",
            headers={"X-User-Id": actor_a},
            json={
                "session_id": "ov-a-3",
                "date": "2026-12-13T19:00:00",
                "entries": [
                    {
                        "name": "Feast",
                        "unit": "g",
                        "dosage": 500,
                        "calories": 1800,
                        "proteins": 130,
                        "fats": 60,
                        "carbs": 200,
                    }
                ],
            },
        ).status_code
        == 201
    )
    ov_a_over = client.get("/workouts/supplements/overview?date=2026-12-13", headers={"X-User-Id": actor_a}).json()
    assert ov_a_over["actual_totals"]["calories"] == 2600.0
    assert ov_a_over["remaining"]["calories"] == -200.0
    assert ov_a_over["remaining"]["proteins_g"] == -10.0

    # Actor B sees target: null, zero totals, remaining: null, and empty sessions list
    ov_b = client.get("/workouts/supplements/overview?date=2026-12-13", headers={"X-User-Id": actor_b})
    assert ov_b.status_code == 200
    data_b = ov_b.json()
    assert data_b["target"] is None
    assert data_b["remaining"] is None
    assert data_b["actual_totals"] == {
        "calories": 0.0,
        "proteins_g": 0.0,
        "fats_g": 0.0,
        "carbs_g": 0.0,
        "entries_count": 0,
    }
    assert data_b["sessions"] == []


def test_gateway_proxies_target_and_overview_routes():
    """Verify gateway exposes GET/PUT /supplements/target and GET /supplements/overview."""
    source = GATEWAY_WORKOUTS_ROUTE_FILE.read_text(encoding="utf-8")
    tree = ast.parse(source)

    found: dict[tuple[str, str], str] = {}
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
            if route_path in {"/supplements/target", "/supplements/overview"}:
                method = dec.func.attr.upper()
                found[(method, route_path)] = ast.get_source_segment(source, node) or ""

    expected = {
        ("GET", "/supplements/target"): "/workouts/supplements/target",
        ("PUT", "/supplements/target"): "/workouts/supplements/target",
        ("GET", "/supplements/overview"): "/workouts/supplements/overview",
    }
    for key, upstream in expected.items():
        assert key in found, f"Missing gateway route {key}"
        assert f"WORKOUTS_SERVICE_URL}}{upstream}" in found[key], f"Gateway route {key} must forward to {upstream}"


def test_migrate_supplements_pg_rejects_sqlite_and_empty_urls():
    """Migration script must strictly reject SQLite, empty, and non-PostgreSQL URLs."""
    for bad_url in (None, "", "   ", "sqlite:///:memory:", "sqlite:///./local.db", "mysql://localhost/db"):
        with pytest.raises(ValueError):
            migrate_supplements_pg(bad_url)


def test_live_postgresql_migration_idempotency_and_string_uid_roundtrip():
    """Run idempotent migration twice on live PostgreSQL workout_supplements and verify string-UID CRUD."""
    first = migrate_supplements_pg(LIVE_PG_URL)
    second = migrate_supplements_pg(LIVE_PG_URL)

    assert first["session_data_user_id_type"] == "character varying"
    assert first["session_data_user_id_max_length"] == 128
    assert first["index_exists"] is True
    assert first["nutrition_targets_exists"] is True

    assert second["altered_user_id"] is False
    assert second["session_data_user_id_type"] == "character varying"
    assert second["index_exists"] is True
    assert second["nutrition_targets_exists"] is True

    # Verify real PostgreSQL round-trip via FastAPI app with synthetic string UID and cleanup in finally
    pg_engine = create_engine(LIVE_PG_URL, echo=False, pool_pre_ping=True)
    PgSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=pg_engine)

    def _override_pg_db():
        db = PgSessionLocal()
        try:
            yield db
        finally:
            db.close()

    uid = f"firebase-uid-pg-test-{uuid.uuid4().hex[:12]}"
    session_id = f"pg-sess-{uuid.uuid4().hex[:12]}"

    app.dependency_overrides[supplements_routers.get_db] = _override_pg_db
    try:
        with TestClient(app) as client:
            put_resp = client.put(
                "/workouts/supplements/target",
                headers={"X-User-Id": uid},
                json={
                    "daily_calories": 2400,
                    "daily_proteins_g": 180,
                    "daily_fats_g": 70,
                    "daily_carbs_g": 260,
                    "notes": "pg integration test",
                },
            )
            assert put_resp.status_code == 200, put_resp.text
            assert put_resp.json()["user_id"] == uid

            post_resp = client.post(
                "/workouts/supplements/session",
                headers={"X-User-Id": uid},
                json={
                    "session_id": session_id,
                    "date": "2026-12-13T10:15:00",
                    "entries": [
                        {
                            "name": "Greek Yogurt",
                            "unit": "g",
                            "dosage": 250,
                            "calories": 800,
                            "proteins": 60,
                            "fats": 20,
                            "carbs": 95,
                        }
                    ],
                },
            )
            assert post_resp.status_code == 201, post_resp.text
            assert post_resp.json()["user_id"] == uid

            ov_resp = client.get(
                "/workouts/supplements/overview?date=2026-12-13",
                headers={"X-User-Id": uid},
            )
            assert ov_resp.status_code == 200, ov_resp.text
            overview = ov_resp.json()
            assert overview["target"]["user_id"] == uid
            assert overview["actual_totals"]["calories"] == 800.0
            assert overview["remaining"]["calories"] == 1600.0
            assert [s["session_id"] for s in overview["sessions"]] == [session_id]
    finally:
        app.dependency_overrides.pop(supplements_routers.get_db, None)
        cleanup_db = PgSessionLocal()
        try:
            cleanup_db.query(supplements_models.SessionDataModel).filter(
                supplements_models.SessionDataModel.user_id == uid
            ).delete()
            cleanup_db.query(supplements_models.NutritionTargetModel).filter(
                supplements_models.NutritionTargetModel.user_id == uid
            ).delete()
            cleanup_db.commit()
        finally:
            cleanup_db.close()
            pg_engine.dispose()
