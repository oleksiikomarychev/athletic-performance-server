import re

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from exercises_service import schemas
from exercises_service.dependencies import get_db
from exercises_service.metrics import EXERCISE_DEFINITIONS_CREATED_TOTAL
from exercises_service.redis_client import RedisClient, get_redis_client
from exercises_service.services.exercise_definition_service import ExerciseDefinitionService
from exercises_service.services.media_storage import MediaStorage, get_media_storage

router = APIRouter(prefix="/definitions")

_ID_PATTERN = re.compile(r"^\d+$")

_MEDIA_CACHE_CONTROL = "public, max-age=86400"

_MAX_IMAGE_SIZE = 10 * 1024 * 1024
_IMAGE_ALLOWED_CONTENT_TYPES: dict[str, set[str]] = {
    "jpg": {"image/jpeg", "image/jpg"},
    "png": {"image/png"},
    "webp": {"image/webp"},
}

_GIF_PATTERNS = {
    "gif": {
        "signatures": [b"GIF87a", b"GIF89a"],
        "content_types": {"image/gif"},
        "max_size": 25 * 1024 * 1024,
    }
}


def _normalize_content_type(content_type: str | None) -> str | None:
    if not content_type:
        return None
    normalized = content_type.split(";", 1)[0].strip().lower()
    return normalized or None


def _validate_image_upload(file: UploadFile, data: bytes) -> str:
    if len(data) > _MAX_IMAGE_SIZE:
        max_mb = _MAX_IMAGE_SIZE // (1024 * 1024)
        raise HTTPException(
            status_code=413,
            detail=f"Image file too large (max {max_mb}MB)",
        )

    detected_ext: str | None = None
    if data.startswith(b"\xff\xd8\xff"):
        detected_ext = "jpg"
    elif data.startswith(b"\x89PNG\r\n\x1a\n"):
        detected_ext = "png"
    elif len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        detected_ext = "webp"

    if detected_ext is None:
        raise HTTPException(
            status_code=400,
            detail="Invalid or unsupported image format. Only JPEG, PNG, and WebP files are supported.",
        )

    allowed_content_types = _IMAGE_ALLOWED_CONTENT_TYPES[detected_ext]
    normalized_ct = _normalize_content_type(file.content_type)
    if normalized_ct and normalized_ct not in allowed_content_types:
        expected = ", ".join(sorted(allowed_content_types))
        raise HTTPException(
            status_code=400,
            detail=f"Invalid content-type for {detected_ext.upper()}: {file.content_type}. Expected: {expected}",
        )

    return detected_ext


def _validate_gif_upload(file: UploadFile, data: bytes) -> str:
    gif_config = _GIF_PATTERNS["gif"]

    if len(data) > gif_config["max_size"]:
        max_mb = gif_config["max_size"] // (1024 * 1024)
        raise HTTPException(
            status_code=413,
            detail=f"GIF file too large (max {max_mb}MB)",
        )

    is_gif = any(data.startswith(signature) for signature in gif_config["signatures"])
    if not is_gif:
        raise HTTPException(
            status_code=400,
            detail="Invalid or unsupported file format. Only GIF files are supported.",
        )

    normalized_ct = _normalize_content_type(file.content_type)
    if normalized_ct and normalized_ct not in gif_config["content_types"]:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid content-type for GIF: {file.content_type}. Expected: image/gif",
        )

    return "gif"


def _parse_list_query_param(values: list[str] | None) -> list[str] | None:
    """Parse query list parameter supporting both comma-separated and repeated forms."""
    if not values:
        return None
    parsed: list[str] = []
    seen: set[str] = set()
    for raw in values:
        if not raw:
            continue
        for part in raw.split(","):
            cleaned = part.strip()
            if cleaned:
                key = cleaned.lower()
                if key not in seen:
                    seen.add(key)
                    parsed.append(cleaned)
    return parsed or None


@router.get(
    "",
    response_model=list[schemas.ExerciseListSummaryResponse] | list[schemas.ExerciseListResponse],
    include_in_schema=False,
)
@router.get(
    "/",
    response_model=list[schemas.ExerciseListSummaryResponse] | list[schemas.ExerciseListResponse],
)
async def list_exercise_definitions(
    ids: str | None = None,
    limit: int = Query(50, ge=1, le=2000),
    offset: int = Query(0, ge=0),
    muscle_group: list[str] | None = Query(None),
    equipment: list[str] | None = Query(None),
    equipment_detail: list[str] | None = Query(None),
    movement_type: list[str] | None = Query(None),
    region: list[str] | None = Query(None),
    catalog_tier: list[str] | None = Query(None),
    search: str | None = None,
    include_instructions: bool = False,
    db: AsyncSession = Depends(get_db),
    redis_client: RedisClient = Depends(get_redis_client),
) -> list[schemas.ExerciseListSummaryResponse] | list[schemas.ExerciseListResponse]:
    """List exercise definitions with support for filtering by IDs, muscles, equipment, and search."""
    parsed_ids: list[int] | None = None
    if ids:
        id_parts = ids.split(",")
        parsed_ids = []
        for part in id_parts:
            part = part.strip()
            if part and _ID_PATTERN.match(part):
                parsed_ids.append(int(part))
            elif part:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid ID format: '{part}'. All IDs must be valid integers.",
                )
        if not parsed_ids:
            return []

    muscle_groups = _parse_list_query_param(muscle_group)
    equipment_types = _parse_list_query_param(equipment)
    equipment_details = _parse_list_query_param(equipment_detail)
    movement_types = _parse_list_query_param(movement_type)
    regions = _parse_list_query_param(region)
    catalog_tiers = _parse_list_query_param(catalog_tier)
    normalized_search = search.strip() if search and search.strip() else None

    service = ExerciseDefinitionService(db, redis_client)

    if parsed_ids is not None:
        return await service.list_definitions(
            ids=parsed_ids,
            muscle_groups=muscle_groups,
            equipment_types=equipment_types,
            search=normalized_search,
            equipment_details=equipment_details,
            movement_types=movement_types,
            regions=regions,
            catalog_tiers=catalog_tiers,
            include_instructions=include_instructions,
        )

    return await service.list_definitions(
        ids=None,
        limit=limit,
        offset=offset,
        muscle_groups=muscle_groups,
        equipment_types=equipment_types,
        search=normalized_search,
        equipment_details=equipment_details,
        movement_types=movement_types,
        regions=regions,
        catalog_tiers=catalog_tiers,
        include_instructions=include_instructions,
    )


@router.get("/{exercise_list_id}", response_model=schemas.ExerciseListResponse)
async def get_exercise_definition(
    exercise_list_id: int,
    db: AsyncSession = Depends(get_db),
    redis_client: RedisClient = Depends(get_redis_client),
) -> schemas.ExerciseListResponse:
    """Get a single exercise definition by ID."""
    service = ExerciseDefinitionService(db, redis_client)
    definition = await service.get_definition(exercise_list_id)
    if not definition:
        raise HTTPException(status_code=404, detail="Exercise definition not found")
    return definition


@router.post(
    "",
    response_model=schemas.ExerciseListResponse,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
)
@router.post("/", response_model=schemas.ExerciseListResponse, status_code=status.HTTP_201_CREATED)
async def create_exercise_definition(
    exercise: schemas.ExerciseListCreate,
    db: AsyncSession = Depends(get_db),
    redis_client: RedisClient = Depends(get_redis_client),
) -> schemas.ExerciseListResponse:
    """Create a new exercise definition."""
    service = ExerciseDefinitionService(db, redis_client)
    definition = await service.create_definition(exercise)
    EXERCISE_DEFINITIONS_CREATED_TOTAL.inc()
    return definition


@router.post("/{exercise_list_id}/media/image", response_model=schemas.ExerciseListResponse)
async def upload_exercise_image(
    exercise_list_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    redis_client: RedisClient = Depends(get_redis_client),
    media_storage: MediaStorage = Depends(get_media_storage),
) -> schemas.ExerciseListResponse:
    """Upload exercise preview image (JPEG, PNG, or WebP)."""
    service = ExerciseDefinitionService(db, redis_client)
    definition = await service.get_definition(exercise_list_id)
    if not definition:
        raise HTTPException(status_code=404, detail="Exercise definition not found")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")

    ext = _validate_image_upload(file, data)
    media_storage.save_image(exercise_list_id, data, ext)

    update_payload = schemas.ExerciseListCreate(**definition.model_dump(exclude={"id"})).model_copy(
        update={
            "image_url": f"/exercises/definitions/{exercise_list_id}/media/image",
        }
    )
    return await service.update_definition(exercise_list_id, update_payload)


@router.get("/{exercise_list_id}/media/image", response_model=None)
async def get_exercise_image(
    exercise_list_id: int,
    media_storage: MediaStorage = Depends(get_media_storage),
) -> Response:
    """Serve preview image file for specified exercise."""
    read_image = getattr(media_storage, "read_image", None)
    if callable(read_image):
        stored = read_image(exercise_list_id)
        if stored is None:
            raise HTTPException(status_code=404, detail="Exercise image not found")
        return Response(
            content=stored.data,
            media_type=stored.media_type,
            headers={
                "Cache-Control": _MEDIA_CACHE_CONTROL,
                "ETag": stored.etag,
            },
        )

    result = media_storage.get_image(exercise_list_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Exercise image not found")

    image_path, media_type = result
    try:
        etag = media_storage.compute_etag(image_path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Exercise image not found")

    return FileResponse(
        image_path,
        media_type=media_type,
        headers={
            "Cache-Control": _MEDIA_CACHE_CONTROL,
            "ETag": etag,
        },
    )


@router.post("/{exercise_list_id}/media/gif", response_model=schemas.ExerciseListResponse)
async def upload_exercise_gif(
    exercise_list_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    redis_client: RedisClient = Depends(get_redis_client),
    media_storage: MediaStorage = Depends(get_media_storage),
) -> schemas.ExerciseListResponse:
    """Upload animated GIF demonstration for exercise."""
    service = ExerciseDefinitionService(db, redis_client)
    definition = await service.get_definition(exercise_list_id)
    if not definition:
        raise HTTPException(status_code=404, detail="Exercise definition not found")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")

    _validate_gif_upload(file, data)
    media_storage.save_gif(exercise_list_id, data)

    update_payload = schemas.ExerciseListCreate(**definition.model_dump(exclude={"id"})).model_copy(
        update={
            "gif_url": f"/exercises/definitions/{exercise_list_id}/media/gif",
        }
    )
    return await service.update_definition(exercise_list_id, update_payload)


@router.get("/{exercise_list_id}/media/gif", response_model=None)
async def get_exercise_gif(
    exercise_list_id: int,
    media_storage: MediaStorage = Depends(get_media_storage),
) -> Response:
    """Serve GIF file for specified exercise."""
    read_gif = getattr(media_storage, "read_gif", None)
    if callable(read_gif):
        stored = read_gif(exercise_list_id)
        if stored is None:
            raise HTTPException(status_code=404, detail="Exercise gif not found")
        return Response(
            content=stored.data,
            media_type=stored.media_type,
            headers={
                "Cache-Control": _MEDIA_CACHE_CONTROL,
                "ETag": stored.etag,
            },
        )

    result = media_storage.get_gif(exercise_list_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Exercise gif not found")

    gif_path, media_type = result
    try:
        etag = media_storage.compute_etag(gif_path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Exercise gif not found")

    return FileResponse(
        gif_path,
        media_type=media_type,
        headers={
            "Cache-Control": _MEDIA_CACHE_CONTROL,
            "ETag": etag,
        },
    )


@router.put("/{exercise_list_id}", response_model=schemas.ExerciseListResponse)
async def update_exercise_definition(
    exercise_list_id: int,
    exercise_update: schemas.ExerciseListCreate,
    db: AsyncSession = Depends(get_db),
    redis_client: RedisClient = Depends(get_redis_client),
) -> schemas.ExerciseListResponse:
    """Update exercise definition details."""
    service = ExerciseDefinitionService(db, redis_client)
    definition = await service.get_definition(exercise_list_id)
    if not definition:
        raise HTTPException(status_code=404, detail="Exercise definition not found")
    return await service.update_definition(exercise_list_id, exercise_update)


@router.post("/batch-upsert", response_model=list[schemas.ExerciseListResponse])
async def batch_upsert_exercise_definitions(
    exercises: list[schemas.ExerciseListCreate],
    db: AsyncSession = Depends(get_db),
    redis_client: RedisClient = Depends(get_redis_client),
) -> list[schemas.ExerciseListResponse]:
    """Batch upsert multiple exercise definitions."""
    service = ExerciseDefinitionService(db, redis_client)
    return await service.batch_upsert_definitions(exercises)


@router.delete("/{exercise_list_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_exercise_definition(
    exercise_list_id: int,
    db: AsyncSession = Depends(get_db),
    redis_client: RedisClient = Depends(get_redis_client),
) -> None:
    """Delete an exercise definition by ID."""
    service = ExerciseDefinitionService(db, redis_client)
    definition = await service.get_definition(exercise_list_id)
    if not definition:
        raise HTTPException(status_code=404, detail="Exercise definition not found")
    await service.delete_definition(exercise_list_id)
