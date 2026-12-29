from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncGenerator, Iterable
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as redis
import structlog

from .config import get_settings

logger = structlog.get_logger(__name__)

EXERCISE_DEF_TTL_SECONDS = 60 * 60
EXERCISE_LIST_TTL_SECONDS = 30 * 60
EXERCISE_WORKOUT_TTL_SECONDS = 5 * 60

EXERCISE_HOT_TTL = 300
EXERCISE_WARM_TTL = 900
EXERCISE_COLD_TTL = 2700
EXERCISE_LIST_TTL = 1200
EXERCISE_SEARCH_TTL = 120

CATALOG_VERSION_KEY = "exercises:catalog:version"


def exercise_definition_key(definition_id: int) -> str:
    """Return Redis key for a single exercise definition."""
    return f"exercises:def:{definition_id}"


def exercise_definitions_list_key(
    ids: tuple[int, ...] | None,
    *,
    version: int | None = None,
    include_instructions: bool | None = None,
) -> str:
    """Return Redis key for a list of exercise definitions."""
    normalized = ",".join(str(item) for item in ids) if ids else "all"
    if version is None and include_instructions is None:
        return f"exercises:def:list:{normalized}"
    ver_prefix = f"v{version}:" if version is not None else ""
    instr_suffix = f":instr={1 if include_instructions else 0}" if include_instructions is not None else ""
    return f"exercises:{ver_prefix}def:list:{normalized}{instr_suffix}"


def hot_exercise_key(exercise_id: int) -> str:
    return f"exercises:hot:{exercise_id}"


def hot_exercises_list_key() -> str:
    return "exercises:hot:list"


def warm_exercise_key(exercise_id: int) -> str:
    return f"exercises:warm:{exercise_id}"


def warm_exercises_list_key() -> str:
    return "exercises:warm:list"


def cold_exercise_key(exercise_id: int) -> str:
    return f"exercises:cold:{exercise_id}"


def cold_exercises_list_key() -> str:
    return "exercises:cold:list"


def search_cache_key(search_query: str, filters_hash: str = "", *, version: int | None = None) -> str:
    if not search_query and filters_hash:
        digest = filters_hash
    else:
        digest = hashlib.md5(f"{search_query}:{filters_hash}".encode()).hexdigest()[:8]
    if version is not None:
        return f"exercises:v{version}:search:{digest}"
    return f"exercises:search:{digest}"


def filtered_cache_key(filters_hash: str, *, version: int | None = None) -> str:
    if version is not None:
        return f"exercises:v{version}:filtered:{filters_hash}"
    return f"exercises:filtered:{filters_hash}"


def _normalize_filter_values(values: list[str] | None) -> str:
    if not values:
        return ""
    return ",".join(sorted({v.strip().lower() for v in values if isinstance(v, str) and v.strip()}))


def generate_filters_hash(
    muscle_groups: list[str] | None = None,
    equipment_types: list[str] | None = None,
    limit: int | None = None,
    offset: int = 0,
    equipment_details: list[str] | None = None,
    movement_types: list[str] | None = None,
    regions: list[str] | None = None,
    catalog_tiers: list[str] | None = None,
    search: str | None = None,
    include_instructions: bool = False,
) -> str:
    """Generate a stable 8-character MD5 hash representing query filter parameters."""
    mg_part = _normalize_filter_values(muscle_groups)
    eq_part = _normalize_filter_values(equipment_types)
    eqd_part = _normalize_filter_values(equipment_details)
    mt_part = _normalize_filter_values(movement_types)
    reg_part = _normalize_filter_values(regions)
    ct_part = _normalize_filter_values(catalog_tiers)
    search_part = " ".join(search.strip().lower().split()) if search and search.strip() else ""
    instr_part = "1" if include_instructions else "0"
    filter_str = (
        f"mg:{mg_part}|eq:{eq_part}|eqd:{eqd_part}|mt:{mt_part}|reg:{reg_part}|ct:{ct_part}"
        f"|q:{search_part}|instr:{instr_part}|limit={limit}|offset={offset}"
    )
    return hashlib.md5(filter_str.encode("utf-8")).hexdigest()[:8]


def workout_instances_key(user_id: str, workout_id: int) -> str:
    return f"exercises:workout:{user_id}:{workout_id}:instances"


class RedisClient:
    """Async Redis client wrapper with connection pooling and caching helpers."""

    def __init__(self) -> None:
        self._client: redis.Redis | None = None
        self._initialized = False

    async def initialize(self) -> None:
        """Initialize Redis connection pool and verify connectivity."""
        if self._initialized and self._client is not None:
            return

        settings = get_settings()
        try:
            pool = redis.ConnectionPool(
                host=settings.EXERCISES_REDIS_HOST,
                port=settings.EXERCISES_REDIS_PORT,
                db=settings.EXERCISES_REDIS_DB,
                password=settings.EXERCISES_REDIS_PASSWORD,
                encoding="utf-8",
                decode_responses=True,
                max_connections=20,
                retry_on_timeout=True,
                health_check_interval=30,
            )
            self._client = redis.Redis(connection_pool=pool)
            await self._client.ping()
            self._initialized = True
            logger.info(
                "exercises_redis_connected",
                host=settings.EXERCISES_REDIS_HOST,
                port=settings.EXERCISES_REDIS_PORT,
                db=settings.EXERCISES_REDIS_DB,
                max_connections=20,
            )
        except Exception:
            logger.warning("Failed to connect to exercises redis", exc_info=True)
            self._client = None
            self._initialized = False

    @property
    def client(self) -> redis.Redis | None:
        return self._client

    def is_connected(self) -> bool:
        return self._initialized and self._client is not None

    async def close(self) -> None:
        """Close connection pool cleanly."""
        if self._client is None:
            return

        try:
            await self._client.close()
            await self._client.connection_pool.disconnect()
            logger.info("exercises_redis_closed")
        except Exception:
            logger.warning("Failed to close exercises redis connection", exc_info=True)
        finally:
            self._client = None
            self._initialized = False

    async def get_catalog_version(self) -> int:
        """Return the current catalog cache version counter (defaults to 1 on miss/error)."""
        if not self.is_connected() or self._client is None:
            return 1

        try:
            raw = await self._client.get(CATALOG_VERSION_KEY)
            if raw is None:
                return 1
            if isinstance(raw, (bytes, bytearray)):
                raw = raw.decode("utf-8")
            ver = int(raw)
            return ver if ver > 0 else 1
        except Exception:
            logger.warning("Failed to get catalog cache version", exc_info=True)
            return 1

    async def bump_catalog_version(self) -> int:
        """Atomically increment the catalog cache version counter (defaults to 1 on error)."""
        if not self.is_connected() or self._client is None:
            return 1

        try:
            await self._client.setnx(CATALOG_VERSION_KEY, 1)
            new_ver = await self._client.incr(CATALOG_VERSION_KEY)
            return int(new_ver)
        except Exception:
            logger.warning("Failed to bump catalog cache version", exc_info=True)
            return 1

    async def invalidate_exercise_cache(
        self,
        definition_ids: Iterable[int] | None = None,
        invalidate_lists: bool = True,
        specific_list_keys: list[str] | None = None,
    ) -> None:
        """Invalidate single exercise definitions and cached lists via catalog version bump."""
        if not self.is_connected() or self._client is None:
            return

        keys: set[str] = set()

        if definition_ids:
            for definition_id in definition_ids:
                if definition_id is not None:
                    keys.add(exercise_definition_key(int(definition_id)))

        if invalidate_lists:
            if specific_list_keys:
                keys.update(specific_list_keys)
            else:
                keys.add(exercise_definitions_list_key(None))

        if not keys and not invalidate_lists:
            return

        try:
            pipe = self._client.pipeline()
            for key in keys:
                pipe.delete(key)
            if invalidate_lists:
                pipe.setnx(CATALOG_VERSION_KEY, 1)
                pipe.incr(CATALOG_VERSION_KEY)
            await pipe.execute()
            logger.info(
                "Invalidated exercise cache",
                keys_count=len(keys),
                bumped_version=invalidate_lists,
            )
        except Exception:
            logger.warning("Failed to invalidate exercise cache", keys=list(keys), exc_info=True)

    async def get_exercise_from_smart_cache(self, exercise_id: int) -> dict[str, Any] | None:
        """Get cached exercise definition dictionary with TTL refreshment."""
        if not self.is_connected() or self._client is None:
            return None

        cache_key = exercise_definition_key(exercise_id)
        try:
            cached_data = await self._client.get(cache_key)

            if cached_data:
                ttl = await self._client.ttl(cache_key)
                # If remaining TTL is low, extend it to keep warm items cached
                if ttl < 300:
                    await self._client.expire(cache_key, EXERCISE_WARM_TTL)

                if isinstance(cached_data, (bytes, bytearray)):
                    cached_data = cached_data.decode("utf-8")
                return json.loads(cached_data) if isinstance(cached_data, str) else cached_data
        except Exception:
            logger.warning("Failed to get exercise from smart cache", exercise_id=exercise_id, exc_info=True)
            return None

        return None

    async def set_exercise_in_smart_cache(self, exercise_id: int, data: dict[str, Any] | str) -> None:
        """Set cached exercise definition with JSON serialization."""
        if not self.is_connected() or self._client is None:
            return

        cache_key = exercise_definition_key(exercise_id)
        try:
            serialized = json.dumps(data) if isinstance(data, dict) else str(data)
            await self._client.setex(cache_key, EXERCISE_WARM_TTL, serialized)
        except Exception:
            logger.warning("Failed to set exercise in smart cache", exercise_id=exercise_id, exc_info=True)

    async def get_smart_exercise_list(
        self,
        muscle_groups: list[str] | None = None,
        equipment_types: list[str] | None = None,
        limit: int = 50,
        offset: int = 0,
        equipment_details: list[str] | None = None,
        movement_types: list[str] | None = None,
        regions: list[str] | None = None,
        catalog_tiers: list[str] | None = None,
        search: str | None = None,
        include_instructions: bool = False,
    ) -> list[dict[str, Any]] | None:
        """Get cached list of exercise definitions matching filter criteria."""
        if not self.is_connected() or self._client is None:
            return None

        try:
            version = await self.get_catalog_version()
            filters_hash = generate_filters_hash(
                muscle_groups,
                equipment_types,
                limit,
                offset,
                equipment_details=equipment_details,
                movement_types=movement_types,
                regions=regions,
                catalog_tiers=catalog_tiers,
                search=search,
                include_instructions=include_instructions,
            )
            is_search = bool(search and search.strip())
            cache_key = (
                search_cache_key("", filters_hash, version=version)
                if is_search
                else filtered_cache_key(filters_hash, version=version)
            )

            cached_data = await self._client.get(cache_key)
            if cached_data is not None:
                if not is_search:
                    ttl = await self._client.ttl(cache_key)
                    if ttl < 600:
                        await self._client.expire(cache_key, EXERCISE_LIST_TTL)
                if isinstance(cached_data, (bytes, bytearray)):
                    cached_data = cached_data.decode("utf-8")
                parsed = json.loads(cached_data)
                if isinstance(parsed, list):
                    return parsed
        except Exception:
            logger.warning("Failed to get smart exercise list from cache", exc_info=True)
            return None

        return None

    async def set_smart_exercise_list(
        self,
        exercises: list[dict[str, Any]],
        muscle_groups: list[str] | None = None,
        equipment_types: list[str] | None = None,
        limit: int = 50,
        offset: int = 0,
        equipment_details: list[str] | None = None,
        movement_types: list[str] | None = None,
        regions: list[str] | None = None,
        catalog_tiers: list[str] | None = None,
        search: str | None = None,
        include_instructions: bool = False,
    ) -> None:
        """Cache filtered or search list of exercise definitions as JSON."""
        if not self.is_connected() or self._client is None:
            return

        try:
            version = await self.get_catalog_version()
            filters_hash = generate_filters_hash(
                muscle_groups,
                equipment_types,
                limit,
                offset,
                equipment_details=equipment_details,
                movement_types=movement_types,
                regions=regions,
                catalog_tiers=catalog_tiers,
                search=search,
                include_instructions=include_instructions,
            )
            is_search = bool(search and search.strip())
            cache_key = (
                search_cache_key("", filters_hash, version=version)
                if is_search
                else filtered_cache_key(filters_hash, version=version)
            )
            ttl = EXERCISE_SEARCH_TTL if is_search else EXERCISE_LIST_TTL
            serialized_exercises = json.dumps(exercises)
            await self._client.setex(cache_key, ttl, serialized_exercises)
        except Exception:
            logger.warning("Failed to set smart exercise list in cache", exc_info=True)


_redis_client = RedisClient()


async def get_redis_client() -> RedisClient:
    """FastAPI dependency to retrieve shared RedisClient instance."""
    if not _redis_client.is_connected():
        await _redis_client.initialize()
    return _redis_client


async def init_redis() -> None:
    """Initialize Redis client on application startup."""
    await _redis_client.initialize()


async def close_redis() -> None:
    """Close Redis client on application shutdown."""
    await _redis_client.close()


@asynccontextmanager
async def redis_client_context() -> AsyncGenerator[RedisClient, None]:
    """Context manager for using RedisClient in standalone scripts."""
    await _redis_client.initialize()
    try:
        yield _redis_client
    finally:
        await _redis_client.close()
