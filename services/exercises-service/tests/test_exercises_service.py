import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

proto_gen_path = Path(__file__).resolve().parent.parent / "proto_gen"
if str(proto_gen_path) not in sys.path:
    sys.path.insert(0, str(proto_gen_path))

import common_pb2  # noqa: F401, E402
import exercises_pb2  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from exercises_service import schemas  # noqa: E402
from exercises_service.grpc_server import (  # noqa: E402
    ExercisesServicer,
    _proto_exercise_definition,
    _proto_exercise_instance,
)
from exercises_service.main import app  # noqa: E402
from exercises_service.redis_client import (  # noqa: E402
    exercise_definition_key,
    exercise_definitions_list_key,
    generate_filters_hash,
)
from exercises_service.services.exercise_service import ExerciseService  # noqa: E402


def test_schemas_enums_and_models():
    """Verify schema models and StrEnum serialization."""
    assert schemas.MovementType.compound == "compound"
    assert schemas.MovementType.isolation == "isolation"
    assert schemas.Region.upper == "upper"
    assert schemas.Region.lower == "lower"
    assert schemas.EffortType.RPE == "RPE"
    assert schemas.EffortType.RIR == "RIR"

    payload = schemas.ExerciseListCreate(
        name="Bench Press",
        muscle_group="Chest",
        equipment="Barbell",
        movement_type=schemas.MovementType.compound,
        region=schemas.Region.upper,
    )
    assert payload.name == "Bench Press"
    assert payload.movement_type == "compound"

    response = schemas.ExerciseListResponse(
        id=1,
        name="Bench Press",
        muscle_group="Chest",
        equipment="Barbell",
        movement_type=schemas.MovementType.compound,
        region=schemas.Region.upper,
    )
    assert response.id == 1
    assert response.model_dump()["movement_type"] == "compound"


def test_redis_key_generation():
    """Verify consistent Redis keys and filter hash generation."""
    key = exercise_definition_key(42)
    assert key == "exercises:def:42"

    list_key_all = exercise_definitions_list_key(None)
    assert list_key_all == "exercises:def:list:all"

    list_key_ids = exercise_definitions_list_key((1, 2, 3))
    assert list_key_ids == "exercises:def:list:1,2,3"

    hash1 = generate_filters_hash(["chest"], ["barbell"], 10, 0)
    hash2 = generate_filters_hash(["chest"], ["barbell"], 10, 0)
    assert hash1 == hash2
    assert len(hash1) == 8


def test_proto_conversion():
    """Verify conversion between Pydantic models and Protobuf messages."""
    defn = schemas.ExerciseListResponse(
        id=10,
        name="Squat",
        muscle_group="Legs",
        equipment="Barbell",
        image_url="http://example.com/img.png",
        gif_url="http://example.com/squat.gif",
    )
    proto_msg = _proto_exercise_definition(defn)
    assert proto_msg is not None
    assert proto_msg.id == 10
    assert proto_msg.name == "Squat"
    assert proto_msg.muscle_group == "Legs"
    assert proto_msg.equipment == "Barbell"
    assert proto_msg.media_image == "http://example.com/img.png"
    assert proto_msg.media_gif == "http://example.com/squat.gif"

    assert _proto_exercise_definition(None) is None
    assert _proto_exercise_instance(None) is None


def test_health_endpoints():
    """Verify health endpoints return ok."""
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}

    resp2 = client.get("/exercises/health")
    assert resp2.status_code == 200
    assert resp2.json() == {"status": "ok"}


def test_muscles_endpoint():
    """Verify muscles endpoint returns list of MuscleInfo."""
    ExerciseService.MUSCLE_LABELS = {
        "chest": {"label": "Chest", "group": "Upper Body"},
        "quads": {"label": "Quadriceps", "group": "Lower Body"},
    }
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/exercises/muscles")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 2
    assert any(m["key"] == "chest" and m["label"] == "Chest" for m in data)


@pytest.mark.asyncio
async def test_list_definitions_route_mocked():
    """Verify list exercise definitions endpoint routing and parsing."""
    client = TestClient(app, raise_server_exceptions=False)

    fake_exercises = [
        schemas.ExerciseListResponse(
            id=1,
            name="Bench Press",
            muscle_group="Chest",
            equipment="Barbell",
        )
    ]

    with patch(
        "exercises_service.services.exercise_definition_service.ExerciseDefinitionService.list_definitions",
        new_callable=AsyncMock,
    ) as mock_list:
        mock_list.return_value = fake_exercises

        # Test route with trailing slash
        resp1 = client.get("/exercises/definitions/")
        assert resp1.status_code == 200
        assert len(resp1.json()) == 1
        assert resp1.json()[0]["name"] == "Bench Press"

        # Test route without trailing slash (no redirect)
        resp2 = client.get("/exercises/definitions")
        assert resp2.status_code == 200
        assert len(resp2.json()) == 1


@pytest.mark.asyncio
async def test_create_and_compat_get_definition_route():
    """Verify create definition and backward-compatible GET /exercises/{id} route."""
    client = TestClient(app, raise_server_exceptions=False)

    sample_ex = schemas.ExerciseListResponse(
        id=7,
        name="Deadlift",
        muscle_group="Back",
        equipment="Barbell",
    )

    with patch(
        "exercises_service.services.exercise_definition_service.ExerciseDefinitionService.create_definition",
        new_callable=AsyncMock,
    ) as mock_create:
        mock_create.return_value = sample_ex
        resp = client.post(
            "/exercises/definitions/",
            json={"name": "Deadlift", "muscle_group": "Back", "equipment": "Barbell"},
        )
        assert resp.status_code == 201
        assert resp.json()["id"] == 7
        assert resp.json()["name"] == "Deadlift"

    # Test backward compatibility alias /exercises/{id}
    with patch(
        "exercises_service.services.exercise_definition_service.ExerciseDefinitionService.get_definition",
        new_callable=AsyncMock,
    ) as mock_get:
        mock_get.return_value = sample_ex
        resp_compat = client.get("/exercises/7")
        assert resp_compat.status_code == 200
        assert resp_compat.json()["name"] == "Deadlift"


@pytest.mark.asyncio
async def test_grpc_servicer_get_exercise():
    """Verify gRPC servicer GetExercise method."""
    servicer = ExercisesServicer()
    mock_context = MagicMock()

    sample_ex = schemas.ExerciseListResponse(
        id=15,
        name="Pull-up",
        muscle_group="Back",
        equipment="Bodyweight",
    )

    request = exercises_pb2.GetExerciseRequest(exercise_id=15)

    with patch(
        "exercises_service.services.exercise_definition_service.ExerciseDefinitionService.get_definition",
        new_callable=AsyncMock,
    ) as mock_get:
        mock_get.return_value = sample_ex
        response = await servicer.GetExercise(request, mock_context)
        assert response.exercise.id == 15
        assert response.exercise.name == "Pull-up"
        assert response.exercise.muscle_group == "Back"

    # Test not found
    with patch(
        "exercises_service.services.exercise_definition_service.ExerciseDefinitionService.get_definition",
        new_callable=AsyncMock,
    ) as mock_get:
        mock_get.return_value = None
        response = await servicer.GetExercise(request, mock_context)
        mock_context.set_code.assert_called_once()


class _FakePipeline:
    def __init__(self, store: "_FakeAsyncRedis") -> None:
        self._store = store
        self._ops: list[tuple] = []

    def set(self, key: str, value: str, ex: int | None = None) -> "_FakePipeline":
        self._ops.append(("set", key, value, ex))
        return self

    def delete(self, key: str) -> "_FakePipeline":
        self._ops.append(("delete", key))
        return self

    def setnx(self, key: str, value: int | str) -> "_FakePipeline":
        self._ops.append(("setnx", key, value))
        return self

    def incr(self, key: str) -> "_FakePipeline":
        self._ops.append(("incr", key))
        return self

    async def execute(self) -> list:
        results = []
        for op in self._ops:
            name = op[0]
            if name == "set":
                await self._store.set(op[1], op[2], ex=op[3])
                results.append(True)
            elif name == "delete":
                results.append(await self._store.delete(op[1]))
            elif name == "setnx":
                results.append(await self._store.setnx(op[1], op[2]))
            elif name == "incr":
                results.append(await self._store.incr(op[1]))
        return results


class _FakeAsyncRedis:
    """Minimal async Redis stub for cache isolation and versioned invalidation tests."""

    def __init__(self, *, fail_all: bool = False) -> None:
        self.data: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.fail_all = fail_all

    def _check_fail(self) -> None:
        if self.fail_all:
            raise ConnectionError("Simulated Redis outage")

    async def get(self, key: str) -> str | None:
        self._check_fail()
        return self.data.get(key)

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self._check_fail()
        self.data[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    async def setex(self, key: str, ttl: int, value: str) -> bool:
        self._check_fail()
        self.data[key] = value
        self.ttls[key] = ttl
        return True

    async def ttl(self, key: str) -> int:
        self._check_fail()
        return self.ttls.get(key, -1)

    async def expire(self, key: str, ttl: int) -> bool:
        self._check_fail()
        if key in self.data:
            self.ttls[key] = ttl
            return True
        return False

    async def delete(self, key: str) -> int:
        self._check_fail()
        existed = key in self.data
        self.data.pop(key, None)
        self.ttls.pop(key, None)
        return 1 if existed else 0

    async def setnx(self, key: str, value: int | str) -> bool:
        self._check_fail()
        if key in self.data:
            return False
        self.data[key] = str(value)
        return True

    async def incr(self, key: str) -> int:
        self._check_fail()
        current = int(self.data.get(key, "0"))
        current += 1
        self.data[key] = str(current)
        return current

    def pipeline(self) -> _FakePipeline:
        self._check_fail()
        return _FakePipeline(self)


def _make_fake_redis_client(*, fail_all: bool = False):
    from exercises_service.redis_client import RedisClient

    stub = _FakeAsyncRedis(fail_all=fail_all)
    rc = RedisClient()
    rc._client = stub  # type: ignore[assignment]
    rc._initialized = True
    return rc, stub


async def _create_sqlite_session_factory():
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from exercises_service.database import Base
    from exercises_service.models import ExerciseList  # noqa: F401

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    return engine, factory


async def _seed_catalog(session_factory) -> None:
    from exercises_service.repositories.exercise_repository import ExerciseRepository

    items = [
        {
            "id": 1,
            "name": "Extended Incline Press",
            "muscle_group": "Chest",
            "equipment": "dumbbells",
            "equipment_detail": "dumbbell",
            "movement_type": "compound",
            "region": "upper",
            "catalog_tier": "extended",
            "name_i18n": {"en": "Extended Incline Press", "uk": "Жим гантелей на похилій лаві"},
            "aliases": ["Incline DB Press", "жим гантелей"],
            "instructions": {"en": "Press dumbbells upward.", "uk": "Витисніть гантелі вгору."},
            "instruction_steps": {"en": ["Sit on bench", "Press up"], "uk": ["Сядьте", "Витисніть"]},
            "image_url": "/exercises/definitions/1/media/image",
            "gif_url": "/exercises/definitions/1/media/gif",
            "attribution": "© Gym visual — https://gymvisual.com/",
        },
        {
            "id": 15,
            "name": "Barbell Bench Press",
            "muscle_group": "Chest",
            "equipment": "barbell",
            "equipment_detail": "barbell",
            "movement_type": "compound",
            "region": "upper",
            "catalog_tier": "core",
            "name_i18n": {"en": "Barbell Bench Press", "uk": "Жим штанги лежачи"},
            "aliases": ["Flat Bench", "жим лежачи"],
            "instructions": {"en": "Lower bar to chest and press.", "uk": "Опустіть штангу та витисніть."},
            "instruction_steps": {"en": ["Unrack", "Lower", "Press"], "uk": ["Зніміть", "Опустіть", "Витисніть"]},
            "image_url": "/exercises/definitions/15/media/image",
            "gif_url": "/exercises/definitions/15/media/gif",
        },
        {
            "id": 35,
            "name": "Barbell Back Squat",
            "muscle_group": "Legs",
            "equipment": "barbell",
            "equipment_detail": "barbell",
            "movement_type": "compound",
            "region": "lower",
            "catalog_tier": "core",
            "name_i18n": {"en": "Barbell Back Squat", "uk": "Присідання зі штангою"},
            "aliases": ["Back Squat", "присід"],
            "instructions": {"en": "Squat down and stand up.", "uk": "Присядьте та підніміться."},
            "instruction_steps": {"en": ["Brace", "Squat", "Stand"], "uk": ["Напружте кор", "Присядьте", "Встаньте"]},
        },
        {
            "id": 50,
            "name": "EZ Bar Curl",
            "muscle_group": "Arms",
            "equipment": "barbell",
            "equipment_detail": "ez_barbell",
            "movement_type": "isolation",
            "region": "upper",
            "catalog_tier": "extended",
            "name_i18n": {"en": "EZ Bar Curl", "uk": "Згинання рук з EZ-грифом"},
            "aliases": ["Bicep Curl"],
            "instructions": {"en": "Curl bar up.", "uk": "Зігніть руки зі штангою."},
            "instruction_steps": {"en": ["Grip bar", "Curl"], "uk": ["Візьміть гриф", "Зігніть"]},
        },
    ]

    async with session_factory() as db:
        for payload in items:
            await ExerciseRepository.create_exercise_definition(db, payload)
        await db.commit()


def test_filters_hash_order_independence_and_isolation():
    """Filter hash must sort list inputs and isolate all filter dimensions including search."""
    h_a = generate_filters_hash(
        ["Chest", "Back"],
        ["barbell", "dumbbells"],
        50,
        0,
        equipment_details=["ez_barbell", "kettlebell"],
        movement_types=["compound"],
        regions=["upper"],
        catalog_tiers=["core"],
        search="жим",
        include_instructions=False,
    )
    h_b = generate_filters_hash(
        ["back", "chest"],
        ["dumbbells", "barbell"],
        50,
        0,
        equipment_details=["kettlebell", "ez_barbell"],
        movement_types=["COMPOUND"],
        regions=["UPPER"],
        catalog_tiers=["CORE"],
        search="  Жим  ",
        include_instructions=False,
    )
    assert h_a == h_b
    assert len(h_a) == 8

    h_diff_search = generate_filters_hash(search="присід")
    h_same_no_search = generate_filters_hash(search="жим")
    assert h_diff_search != h_same_no_search

    h_instr_false = generate_filters_hash(limit=50, offset=0, include_instructions=False)
    h_instr_true = generate_filters_hash(limit=50, offset=0, include_instructions=True)
    assert h_instr_false != h_instr_true

    h_tier_core = generate_filters_hash(catalog_tiers=["core"])
    h_tier_ext = generate_filters_hash(catalog_tiers=["extended"])
    assert h_tier_core != h_tier_ext


@pytest.mark.asyncio
async def test_repository_defer_instructions_and_sqlite_search_ranking():
    """Repository defers heavy JSONB instructions on compact list and ranks core first."""
    from sqlalchemy import inspect as sa_inspect

    from exercises_service.repositories.exercise_repository import ExerciseRepository

    engine, factory = await _create_sqlite_session_factory()
    try:
        await _seed_catalog(factory)

        async with factory() as db:
            compact = await ExerciseRepository.list_exercise_definitions(
                db,
                include_instructions=False,
            )
            assert len(compact) == 4
            for obj in compact:
                unloaded = sa_inspect(obj).unloaded
                assert "instructions" in unloaded
                assert "instruction_steps" in unloaded

        async with factory() as db:
            # Both id=1 (extended) and id=15 (core) match "жим"; core MUST come first despite higher ID.
            results = await ExerciseRepository.list_exercise_definitions(
                db,
                search="жим",
                include_instructions=False,
            )
            assert [r.id for r in results] == [15, 1]

            # Short query and uppercase Cyrillic search
            results_upper = await ExerciseRepository.list_exercise_definitions(
                db,
                search="ПРИСІД",
                include_instructions=False,
            )
            assert [r.id for r in results_upper] == [35]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_repository_postgresql_search_branch():
    """Verify PostgreSQL dialect branch uses pg_trgm for len>=3 and skips SET LOCAL for len<3."""
    from exercises_service.repositories.exercise_repository import ExerciseRepository

    mock_db = MagicMock()
    mock_db.bind = MagicMock()
    mock_db.bind.dialect.name = "postgresql"
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_db.execute = AsyncMock(return_value=mock_result)

    await ExerciseRepository.list_exercise_definitions(mock_db, search="жим")
    assert mock_db.execute.call_count == 2
    first_sql = str(mock_db.execute.call_args_list[0].args[0])
    second_sql = str(mock_db.execute.call_args_list[1].args[0])
    assert "pg_trgm.similarity_threshold" in first_sql
    assert "similarity" in second_sql.lower()
    assert "catalog_tier" in second_sql.lower()

    # Short query (< 3 chars): should not issue SET LOCAL
    mock_db.execute.reset_mock()
    await ExerciseRepository.list_exercise_definitions(mock_db, search="ez")
    assert mock_db.execute.call_count == 1
    short_sql = str(mock_db.execute.call_args_list[0].args[0])
    assert "pg_trgm.similarity_threshold" not in short_sql
    assert "similarity" in short_sql.lower()


@pytest.mark.asyncio
async def test_compact_projection_filtering_and_cache_isolation():
    """End-to-end API test for compact projection, rich filters, search cache isolation, and invalidation."""
    from exercises_service.dependencies import get_db
    from exercises_service.redis_client import CATALOG_VERSION_KEY, EXERCISE_SEARCH_TTL, get_redis_client

    engine, factory = await _create_sqlite_session_factory()
    fake_rc, fake_store = _make_fake_redis_client()

    async def _override_db():
        async with factory() as session:
            yield session

    async def _override_redis():
        return fake_rc

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_redis_client] = _override_redis

    try:
        await _seed_catalog(factory)
        client = TestClient(app, raise_server_exceptions=True)

        # 1. Default list omits instructions & instruction_steps completely
        resp_default = client.get("/exercises/definitions/?limit=50&offset=0")
        assert resp_default.status_code == 200
        items = resp_default.json()
        assert len(items) == 4
        for item in items:
            assert "instructions" not in item
            assert "instruction_steps" not in item
            assert "name_i18n" in item
            assert "catalog_tier" in item
            assert "equipment_detail" in item

        # 2. Explicit include_instructions=true includes instructions & instruction_steps
        resp_full_list = client.get("/exercises/definitions/?ids=15,35&include_instructions=true")
        assert resp_full_list.status_code == 200
        full_items = resp_full_list.json()
        assert [i["id"] for i in full_items] == [15, 35]
        for item in full_items:
            assert "instructions" in item and item["instructions"]["uk"]
            assert "instruction_steps" in item and len(item["instruction_steps"]["en"]) >= 2

        # 3. ids without include_instructions omits instructions and uses separate cache key
        resp_ids_compact = client.get("/exercises/definitions/?ids=15,35")
        assert resp_ids_compact.status_code == 200
        for item in resp_ids_compact.json():
            assert "instructions" not in item
            assert "instruction_steps" not in item
        assert "exercises:v1:def:list:15,35:instr=1" in fake_store.data
        assert "exercises:v1:def:list:15,35:instr=0" in fake_store.data

        # Repeat both calls to verify cache-hit paths preserve projection cleanly
        resp_full_cached = client.get("/exercises/definitions/?ids=15,35&include_instructions=true")
        assert resp_full_cached.status_code == 200
        assert all("instructions" in item for item in resp_full_cached.json())
        resp_compact_cached = client.get("/exercises/definitions/?ids=15,35")
        assert resp_compact_cached.status_code == 200
        assert all("instructions" not in item for item in resp_compact_cached.json())

        # 4. Detail endpoint ALWAYS returns instructions & instruction_steps
        resp_detail = client.get("/exercises/definitions/15")
        assert resp_detail.status_code == 200
        detail = resp_detail.json()
        assert detail["instructions"]["en"] == "Lower bar to chest and press."
        assert detail["instruction_steps"]["uk"] == ["Зніміть", "Опустіть", "Витисніть"]

        # 5. Limit upper bound (2000 allowed, 2001 rejected)
        assert client.get("/exercises/definitions/?limit=2000").status_code == 200
        assert client.get("/exercises/definitions/?limit=2001").status_code == 422

        # 6. Rich filtering: repeated query params AND comma-separated params
        resp_repeated = client.get(
            "/exercises/definitions/?equipment=barbell&equipment=dumbbells&catalog_tier=core&movement_type=compound"
        )
        assert resp_repeated.status_code == 200
        assert [i["id"] for i in resp_repeated.json()] == [15, 35]

        resp_comma = client.get(
            "/exercises/definitions/?equipment=Barbell,Dumbbells&equipment_detail=ez_barbell&region=upper"
        )
        assert resp_comma.status_code == 200
        assert [i["id"] for i in resp_comma.json()] == [50]

        # 7. Multilingual search cache isolation: ?search=жим vs ?search=присід NEVER collide
        resp_press = client.get("/exercises/definitions/?search=жим")
        assert resp_press.status_code == 200
        assert [i["id"] for i in resp_press.json()] == [15, 1]

        resp_squat = client.get("/exercises/definitions/?search=присід")
        assert resp_squat.status_code == 200
        assert [i["id"] for i in resp_squat.json()] == [35]

        # Verify search entries used versioned search prefix and short TTL
        search_keys = [k for k in fake_store.data if k.startswith("exercises:v1:search:")]
        assert len(search_keys) == 2
        for k in search_keys:
            assert fake_store.ttls[k] == EXERCISE_SEARCH_TTL

        # 8. Versioned invalidation on create bumps version 1 -> 2 so cached lists refresh immediately
        resp_create = client.post(
            "/exercises/definitions/",
            json={
                "name": "Goblet Squat",
                "muscle_group": "Legs",
                "equipment": "dumbbells",
                "equipment_detail": "kettlebell",
                "movement_type": "compound",
                "region": "lower",
                "name_i18n": {"en": "Goblet Squat", "uk": "Гоблет присід"},
            },
        )
        assert resp_create.status_code == 201
        assert resp_create.json()["catalog_tier"] == "custom"
        assert fake_store.data.get(CATALOG_VERSION_KEY) == "2"

        # Now searching "присід" hits DB under v2 and returns BOTH core squat (35) and new Goblet Squat
        resp_squat_after = client.get("/exercises/definitions/?search=присід")
        assert resp_squat_after.status_code == 200
        ids_after = [i["id"] for i in resp_squat_after.json()]
        assert ids_after[0] == 35
        assert len(ids_after) == 2
        assert any(k.startswith("exercises:v2:search:") for k in fake_store.data)

        # Verify custom exercise (null instructions) includes instructions=None when include_instructions=true
        goblet_id = resp_create.json()["id"]
        resp_custom_full = client.get(f"/exercises/definitions/?ids={goblet_id}&include_instructions=true")
        assert resp_custom_full.status_code == 200
        assert "instructions" in resp_custom_full.json()[0]
        assert "instruction_steps" in resp_custom_full.json()[0]
        assert resp_custom_full.json()[0]["instructions"] is None
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_redis_client, None)
        await engine.dispose()


@pytest.mark.asyncio
async def test_redis_outage_graceful_degradation():
    """When Redis fails on every operation, list/search/get/create degrade cleanly to DB."""
    from exercises_service.dependencies import get_db
    from exercises_service.redis_client import get_redis_client

    engine, factory = await _create_sqlite_session_factory()
    broken_rc, _ = _make_fake_redis_client(fail_all=True)

    async def _override_db():
        async with factory() as session:
            yield session

    async def _override_redis():
        return broken_rc

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_redis_client] = _override_redis

    try:
        await _seed_catalog(factory)
        client = TestClient(app, raise_server_exceptions=True)

        resp_search = client.get("/exercises/definitions/?search=squat")
        assert resp_search.status_code == 200
        assert [i["id"] for i in resp_search.json()] == [35]

        resp_get = client.get("/exercises/definitions/15")
        assert resp_get.status_code == 200
        assert resp_get.json()["name"] == "Barbell Bench Press"

        resp_create = client.post(
            "/exercises/definitions/",
            json={"name": "Push-Up", "muscle_group": "Chest", "equipment": "bodyweight"},
        )
        assert resp_create.status_code == 201
        assert resp_create.json()["name"] == "Push-Up"
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_redis_client, None)
        await engine.dispose()


_VALID_JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
_VALID_PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 16
_VALID_WEBP_BYTES = b"RIFF\x1a\x00\x00\x00WEBPVP8 " + b"\x00" * 16
_VALID_GIF89A_BYTES = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff"
    b"!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
)


@pytest.mark.asyncio
async def test_media_upload_and_serving_preserves_image_and_gif(tmp_path, monkeypatch):
    """Sequential JPEG image and GIF89a uploads preserve both URLs and serve proper cache headers."""
    from exercises_service.config import get_settings
    from exercises_service.dependencies import get_db
    from exercises_service.redis_client import get_redis_client

    monkeypatch.setenv("EXERCISES_MEDIA_DIR", str(tmp_path))
    get_settings.cache_clear()

    engine, factory = await _create_sqlite_session_factory()
    fake_rc, _ = _make_fake_redis_client()

    async def _override_db():
        async with factory() as session:
            yield session

    async def _override_redis():
        return fake_rc

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_redis_client] = _override_redis

    try:
        await _seed_catalog(factory)
        client = TestClient(app, raise_server_exceptions=True)

        # Exercise 35 starts with no image_url and no gif_url.
        resp_img_up = client.post(
            "/exercises/definitions/35/media/image",
            files={"file": ("squat.jpg", _VALID_JPEG_BYTES, "image/jpeg")},
        )
        assert resp_img_up.status_code == 200
        body_img = resp_img_up.json()
        assert body_img["image_url"] == "/exercises/definitions/35/media/image"
        assert body_img["gif_url"] is None

        # Follow-up GIF upload MUST preserve image_url (no mutual wiping).
        resp_gif_up = client.post(
            "/exercises/definitions/35/media/gif",
            files={"file": ("squat.gif", _VALID_GIF89A_BYTES, "image/gif")},
        )
        assert resp_gif_up.status_code == 200
        body_gif = resp_gif_up.json()
        assert body_gif["image_url"] == "/exercises/definitions/35/media/image"
        assert body_gif["gif_url"] == "/exercises/definitions/35/media/gif"

        # GET detail confirms both URLs are persisted.
        resp_detail = client.get("/exercises/definitions/35")
        assert resp_detail.status_code == 200
        assert resp_detail.json()["image_url"] == "/exercises/definitions/35/media/image"
        assert resp_detail.json()["gif_url"] == "/exercises/definitions/35/media/gif"

        # GET /media/image serves JPEG with Cache-Control and ETag.
        resp_img_get = client.get("/exercises/definitions/35/media/image")
        assert resp_img_get.status_code == 200
        assert resp_img_get.headers["content-type"] == "image/jpeg"
        assert resp_img_get.headers["cache-control"] == "public, max-age=86400"
        assert resp_img_get.headers.get("etag")
        assert resp_img_get.content == _VALID_JPEG_BYTES

        # GET /media/gif serves GIF with Cache-Control and ETag.
        resp_gif_get = client.get("/exercises/definitions/35/media/gif")
        assert resp_gif_get.status_code == 200
        assert resp_gif_get.headers["content-type"] == "image/gif"
        assert resp_gif_get.headers["cache-control"] == "public, max-age=86400"
        assert resp_gif_get.headers.get("etag")
        assert resp_gif_get.content == _VALID_GIF89A_BYTES

        # Verify on-disk layout in tmp_path.
        media_dir = tmp_path / "35"
        assert (media_dir / "image.jpg").is_file()
        assert (media_dir / "animation.gif").is_file()
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_redis_client, None)
        get_settings.cache_clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_media_image_png_and_webp_replace_stale_extensions_preserving_gif(tmp_path, monkeypatch):
    """Uploading PNG then WebP cleans up previous image.* extensions while preserving gif_url and animation.gif."""
    from exercises_service.config import get_settings
    from exercises_service.dependencies import get_db
    from exercises_service.redis_client import get_redis_client

    monkeypatch.setenv("EXERCISES_MEDIA_DIR", str(tmp_path))
    get_settings.cache_clear()

    engine, factory = await _create_sqlite_session_factory()
    fake_rc, _ = _make_fake_redis_client()

    async def _override_db():
        async with factory() as session:
            yield session

    async def _override_redis():
        return fake_rc

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_redis_client] = _override_redis

    try:
        await _seed_catalog(factory)
        client = TestClient(app, raise_server_exceptions=True)

        # Seed initial JPEG + GIF.
        assert (
            client.post(
                "/exercises/definitions/35/media/image",
                files={"file": ("squat.jpg", _VALID_JPEG_BYTES, "image/jpeg")},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/exercises/definitions/35/media/gif",
                files={"file": ("squat.gif", _VALID_GIF89A_BYTES, "image/gif")},
            ).status_code
            == 200
        )

        media_dir = tmp_path / "35"
        assert (media_dir / "image.jpg").is_file()

        # Replace with PNG: image.jpg must be removed, image.png stored, gif_url & animation.gif preserved.
        resp_png = client.post(
            "/exercises/definitions/35/media/image",
            files={"file": ("squat.png", _VALID_PNG_BYTES, "image/png")},
        )
        assert resp_png.status_code == 200
        assert resp_png.json()["image_url"] == "/exercises/definitions/35/media/image"
        assert resp_png.json()["gif_url"] == "/exercises/definitions/35/media/gif"
        assert not (media_dir / "image.jpg").exists()
        assert (media_dir / "image.png").is_file()
        assert (media_dir / "animation.gif").is_file()

        get_png = client.get("/exercises/definitions/35/media/image")
        assert get_png.status_code == 200
        assert get_png.headers["content-type"] == "image/png"
        assert get_png.headers["cache-control"] == "public, max-age=86400"
        assert get_png.headers.get("etag")
        assert get_png.content == _VALID_PNG_BYTES

        # Replace with WebP: image.png must be removed, image.webp stored, gif_url & animation.gif preserved.
        resp_webp = client.post(
            "/exercises/definitions/35/media/image",
            files={"file": ("squat.webp", _VALID_WEBP_BYTES, "image/webp")},
        )
        assert resp_webp.status_code == 200
        assert resp_webp.json()["image_url"] == "/exercises/definitions/35/media/image"
        assert resp_webp.json()["gif_url"] == "/exercises/definitions/35/media/gif"
        assert not (media_dir / "image.png").exists()
        assert (media_dir / "image.webp").is_file()
        assert (media_dir / "animation.gif").is_file()

        get_webp = client.get("/exercises/definitions/35/media/image")
        assert get_webp.status_code == 200
        assert get_webp.headers["content-type"] == "image/webp"
        assert get_webp.headers["cache-control"] == "public, max-age=86400"
        assert get_webp.headers.get("etag")
        assert get_webp.content == _VALID_WEBP_BYTES

        # GIF endpoint still works untouched.
        get_gif = client.get("/exercises/definitions/35/media/gif")
        assert get_gif.status_code == 200
        assert get_gif.headers["content-type"] == "image/gif"
        assert get_gif.content == _VALID_GIF89A_BYTES
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_redis_client, None)
        get_settings.cache_clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_media_upload_validation_rejects_bad_format_content_type_and_oversize(tmp_path, monkeypatch):
    """Invalid bytes, mismatched content-type (400), and >10 MB image (413) leave files and DB unchanged."""
    from exercises_service.config import get_settings
    from exercises_service.dependencies import get_db
    from exercises_service.redis_client import get_redis_client

    monkeypatch.setenv("EXERCISES_MEDIA_DIR", str(tmp_path))
    get_settings.cache_clear()

    engine, factory = await _create_sqlite_session_factory()
    fake_rc, _ = _make_fake_redis_client()

    async def _override_db():
        async with factory() as session:
            yield session

    async def _override_redis():
        return fake_rc

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_redis_client] = _override_redis

    try:
        await _seed_catalog(factory)
        client = TestClient(app, raise_server_exceptions=True)

        # Upload a valid JPEG + GIF first so we can verify rejected uploads never overwrite them.
        assert (
            client.post(
                "/exercises/definitions/35/media/image",
                files={"file": ("squat.jpg", _VALID_JPEG_BYTES, "image/jpeg")},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/exercises/definitions/35/media/gif",
                files={"file": ("squat.gif", _VALID_GIF89A_BYTES, "image/gif")},
            ).status_code
            == 200
        )

        # 1. Plain text / corrupted file -> 400.
        resp_corrupt = client.post(
            "/exercises/definitions/35/media/image",
            files={"file": ("notes.txt", b"not an image at all", "text/plain")},
        )
        assert resp_corrupt.status_code == 400

        # 2. Valid JPEG signature with mismatched Content-Type -> 400.
        resp_wrong_ct = client.post(
            "/exercises/definitions/35/media/image",
            files={"file": ("squat.jpg", _VALID_JPEG_BYTES, "image/png")},
        )
        assert resp_wrong_ct.status_code == 400

        # 3. Empty file -> 400.
        resp_empty = client.post(
            "/exercises/definitions/35/media/image",
            files={"file": ("empty.jpg", b"", "image/jpeg")},
        )
        assert resp_empty.status_code == 400

        # 4. Oversized (>10 MB) JPEG -> 413.
        oversized_jpeg = _VALID_JPEG_BYTES + (b"\x00" * (10 * 1024 * 1024))
        resp_too_large = client.post(
            "/exercises/definitions/35/media/image",
            files={"file": ("huge.jpg", oversized_jpeg, "image/jpeg")},
        )
        assert resp_too_large.status_code == 413

        # 5. Non-GIF payload on /media/gif -> 400.
        resp_bad_gif = client.post(
            "/exercises/definitions/35/media/gif",
            files={"file": ("fake.gif", _VALID_JPEG_BYTES, "image/gif")},
        )
        assert resp_bad_gif.status_code == 400

        # Verify existing files on disk and DB fields are completely unchanged.
        media_dir = tmp_path / "35"
        assert (media_dir / "image.jpg").read_bytes() == _VALID_JPEG_BYTES
        assert (media_dir / "animation.gif").read_bytes() == _VALID_GIF89A_BYTES

        detail = client.get("/exercises/definitions/35").json()
        assert detail["image_url"] == "/exercises/definitions/35/media/image"
        assert detail["gif_url"] == "/exercises/definitions/35/media/gif"
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_redis_client, None)
        get_settings.cache_clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_media_get_missing_or_nonexistent_returns_404_without_cache_control(tmp_path, monkeypatch):
    """GET /media/image and /media/gif return 404 with no Cache-Control when file or exercise is missing."""
    from exercises_service.config import get_settings
    from exercises_service.dependencies import get_db
    from exercises_service.redis_client import get_redis_client

    monkeypatch.setenv("EXERCISES_MEDIA_DIR", str(tmp_path))
    get_settings.cache_clear()

    engine, factory = await _create_sqlite_session_factory()
    fake_rc, _ = _make_fake_redis_client()

    async def _override_db():
        async with factory() as session:
            yield session

    async def _override_redis():
        return fake_rc

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_redis_client] = _override_redis

    try:
        await _seed_catalog(factory)
        client = TestClient(app, raise_server_exceptions=True)

        # Existing exercise (id=35) with no files on disk.
        for media_kind in ("image", "gif"):
            resp = client.get(f"/exercises/definitions/35/media/{media_kind}")
            assert resp.status_code == 404
            assert "cache-control" not in resp.headers

        # Nonexistent exercise ID.
        for media_kind in ("image", "gif"):
            resp = client.get(f"/exercises/definitions/999999/media/{media_kind}")
            assert resp.status_code == 404
            assert "cache-control" not in resp.headers

        # Uploading media to a nonexistent exercise returns 404.
        resp_post_img = client.post(
            "/exercises/definitions/999999/media/image",
            files={"file": ("missing.jpg", _VALID_JPEG_BYTES, "image/jpeg")},
        )
        assert resp_post_img.status_code == 404

        resp_post_gif = client.post(
            "/exercises/definitions/999999/media/gif",
            files={"file": ("missing.gif", _VALID_GIF89A_BYTES, "image/gif")},
        )
        assert resp_post_gif.status_code == 404
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_redis_client, None)
        get_settings.cache_clear()
        await engine.dispose()
