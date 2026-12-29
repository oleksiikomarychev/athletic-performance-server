import hashlib
import hmac
import os
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, runtime_checkable
from urllib.parse import quote, urlparse

import httpx

from exercises_service.config import get_settings

IMAGE_MEDIA_TYPES: dict[str, str] = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}
IMAGE_EXTENSIONS: tuple[str, ...] = ("jpg", "jpeg", "png", "webp")
GIF_MEDIA_TYPE: str = "image/gif"
GIF_FILENAME: str = "animation.gif"


@dataclass(frozen=True)
class StoredMediaBytes:
    """In-memory media payload returned by remote object-storage backends (e.g. RustFS/S3)."""

    data: bytes
    media_type: str
    etag: str


def compute_file_etag(path: Path) -> str:
    """Compute a deterministic quoted ETag from file size and mtime_ns."""
    stat_result = path.stat()
    raw = f"{stat_result.st_size}:{stat_result.st_mtime_ns}".encode()
    digest = hashlib.sha256(raw).hexdigest()[:32]
    return f'"{digest}"'


def compute_bytes_etag(data: bytes) -> str:
    """Compute a deterministic quoted ETag from raw object bytes."""
    digest = hashlib.sha256(data).hexdigest()[:32]
    return f'"{digest}"'


def _atomic_write(target: Path, data: bytes) -> None:
    """Atomically write bytes to target using a temp file in the same directory."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(data)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


@runtime_checkable
class MediaStorage(Protocol):
    """Abstract storage interface for exercise preview images and GIF animations."""

    def save_image(self, exercise_list_id: int, data: bytes, ext: str) -> Path: ...

    def get_image(self, exercise_list_id: int) -> tuple[Path, str] | None: ...

    def save_gif(self, exercise_list_id: int, data: bytes) -> Path: ...

    def get_gif(self, exercise_list_id: int) -> tuple[Path, str] | None: ...

    def compute_etag(self, path: Path) -> str: ...


class LocalFileMediaStorage:
    """Local filesystem MediaStorage backed by EXERCISES_MEDIA_DIR."""

    def __init__(self, base_dir: Path | str) -> None:
        self.base_dir = Path(base_dir)

    def _exercise_dir(self, exercise_list_id: int) -> Path:
        return self.base_dir / str(exercise_list_id)

    def save_image(self, exercise_list_id: int, data: bytes, ext: str) -> Path:
        normalized_ext = ext.lstrip(".").lower()
        if normalized_ext not in IMAGE_MEDIA_TYPES:
            raise ValueError(f"Unsupported image extension: {ext!r}")

        exercise_dir = self._exercise_dir(exercise_list_id)
        target = exercise_dir / f"image.{normalized_ext}"
        _atomic_write(target, data)

        for existing in exercise_dir.glob("image.*"):
            if existing != target and existing.is_file():
                existing.unlink(missing_ok=True)

        return target

    def get_image(self, exercise_list_id: int) -> tuple[Path, str] | None:
        exercise_dir = self._exercise_dir(exercise_list_id)
        for ext in IMAGE_EXTENSIONS:
            candidate = exercise_dir / f"image.{ext}"
            if candidate.is_file():
                return candidate, IMAGE_MEDIA_TYPES[ext]
        return None

    def save_gif(self, exercise_list_id: int, data: bytes) -> Path:
        target = self._exercise_dir(exercise_list_id) / GIF_FILENAME
        _atomic_write(target, data)
        return target

    def get_gif(self, exercise_list_id: int) -> tuple[Path, str] | None:
        candidate = self._exercise_dir(exercise_list_id) / GIF_FILENAME
        if candidate.is_file():
            return candidate, GIF_MEDIA_TYPE
        return None

    def compute_etag(self, path: Path) -> str:
        return compute_file_etag(path)


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _sigv4_headers(
    *,
    method: str,
    url: str,
    body: bytes,
    access_key: str,
    secret_key: str,
    region: str = "us-east-1",
    service: str = "s3",
    content_type: str | None = None,
) -> dict[str, str]:
    """Build AWS Signature Version 4 headers for path-style S3/RustFS requests (stdlib only)."""
    now = datetime.now(UTC)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")

    parsed = urlparse(url)
    host = parsed.netloc
    canonical_uri = quote(parsed.path or "/", safe="/-_.~")
    canonical_querystring = parsed.query or ""
    payload_hash = hashlib.sha256(body).hexdigest()

    headers_to_sign: dict[str, str] = {
        "host": host,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    if content_type:
        headers_to_sign["content-type"] = content_type

    sorted_keys = sorted(headers_to_sign.keys())
    canonical_headers = "".join(f"{k}:{headers_to_sign[k]}\n" for k in sorted_keys)
    signed_headers = ";".join(sorted_keys)

    canonical_request = "\n".join(
        [
            method.upper(),
            canonical_uri,
            canonical_querystring,
            canonical_headers,
            signed_headers,
            payload_hash,
        ]
    )

    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )

    k_date = _hmac_sha256(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, service)
    k_signing = _hmac_sha256(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    auth_header = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )

    result = {
        "Host": host,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
        "Authorization": auth_header,
    }
    if content_type:
        result["Content-Type"] = content_type
    return result


class S3MediaStorage:
    """S3-compatible (RustFS/MinIO) MediaStorage using stdlib SigV4 + httpx."""

    def __init__(
        self,
        *,
        endpoint: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        prefix: str = "exercises",
        region: str = "us-east-1",
        timeout: float = 15.0,
    ) -> None:
        self.endpoint = endpoint.rstrip("/")
        self.bucket = bucket.strip("/")
        self.prefix = prefix.strip("/")
        self.access_key = access_key
        self.secret_key = secret_key
        self.region = region
        self.timeout = timeout
        self._client: httpx.Client | None = None

    def _get_client(self) -> httpx.Client:
        if self._client is None or self._client.is_closed:
            self._client = httpx.Client(
                timeout=self.timeout,
                limits=httpx.Limits(max_connections=32, max_keepalive_connections=16, keepalive_expiry=30.0),
            )
        return self._client

    def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            self._client.close()
        self._client = None

    def _bucket_url(self) -> str:
        return f"{self.endpoint}/{self.bucket}"

    def _object_key(self, exercise_list_id: int, filename: str) -> str:
        if self.prefix:
            return f"{self.prefix}/{exercise_list_id}/{filename}"
        return f"{exercise_list_id}/{filename}"

    def _object_url(self, key: str) -> str:
        return f"{self.endpoint}/{self.bucket}/{key.lstrip('/')}"

    def _request(
        self,
        method: str,
        url: str,
        *,
        body: bytes = b"",
        content_type: str | None = None,
    ) -> httpx.Response:
        headers = _sigv4_headers(
            method=method,
            url=url,
            body=body,
            access_key=self.access_key,
            secret_key=self.secret_key,
            region=self.region,
            content_type=content_type,
        )
        return self._get_client().request(method, url, headers=headers, content=body if body else None)

    def ensure_bucket(self) -> None:
        """Create the configured S3 bucket if it does not already exist."""
        head = self._request("HEAD", self._bucket_url())
        if head.status_code == 200:
            return
        resp = self._request("PUT", self._bucket_url())
        if resp.status_code not in (200, 204, 409):
            raise RuntimeError(f"Failed to create S3 bucket {self.bucket!r}: {resp.status_code} {resp.text}")

    def _put_object(self, key: str, data: bytes, content_type: str) -> None:
        resp = self._request("PUT", self._object_url(key), body=data, content_type=content_type)
        if resp.status_code not in (200, 201, 204):
            raise RuntimeError(f"Failed to upload S3 object {key!r}: {resp.status_code} {resp.text}")

    def _head_object(self, key: str) -> bool:
        resp = self._request("HEAD", self._object_url(key))
        return resp.status_code == 200

    def _get_object(self, key: str, fallback_media_type: str) -> StoredMediaBytes | None:
        resp = self._request("GET", self._object_url(key))
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            raise RuntimeError(f"Failed to fetch S3 object {key!r}: {resp.status_code} {resp.text}")
        data = resp.content
        etag = resp.headers.get("etag") or compute_bytes_etag(data)
        media_type = resp.headers.get("content-type") or fallback_media_type
        return StoredMediaBytes(data=data, media_type=media_type, etag=etag)

    def _delete_object(self, key: str) -> None:
        self._request("DELETE", self._object_url(key))

    def save_image(self, exercise_list_id: int, data: bytes, ext: str) -> Path:
        normalized_ext = ext.lstrip(".").lower()
        if normalized_ext not in IMAGE_MEDIA_TYPES:
            raise ValueError(f"Unsupported image extension: {ext!r}")
        key = self._object_key(exercise_list_id, f"image.{normalized_ext}")
        self._put_object(key, data, IMAGE_MEDIA_TYPES[normalized_ext])
        for other_ext in IMAGE_EXTENSIONS:
            if other_ext != normalized_ext:
                self._delete_object(self._object_key(exercise_list_id, f"image.{other_ext}"))
        return Path(key)

    def get_image(self, exercise_list_id: int) -> tuple[Path, str] | None:
        for ext in IMAGE_EXTENSIONS:
            key = self._object_key(exercise_list_id, f"image.{ext}")
            if self._head_object(key):
                return Path(key), IMAGE_MEDIA_TYPES[ext]
        return None

    def read_image(self, exercise_list_id: int) -> StoredMediaBytes | None:
        for ext in IMAGE_EXTENSIONS:
            key = self._object_key(exercise_list_id, f"image.{ext}")
            found = self._get_object(key, IMAGE_MEDIA_TYPES[ext])
            if found is not None:
                return found
        return None

    def save_gif(self, exercise_list_id: int, data: bytes) -> Path:
        key = self._object_key(exercise_list_id, GIF_FILENAME)
        self._put_object(key, data, GIF_MEDIA_TYPE)
        return Path(key)

    def get_gif(self, exercise_list_id: int) -> tuple[Path, str] | None:
        key = self._object_key(exercise_list_id, GIF_FILENAME)
        if self._head_object(key):
            return Path(key), GIF_MEDIA_TYPE
        return None

    def read_gif(self, exercise_list_id: int) -> StoredMediaBytes | None:
        key = self._object_key(exercise_list_id, GIF_FILENAME)
        return self._get_object(key, GIF_MEDIA_TYPE)

    def compute_etag(self, path: Path) -> str:
        return compute_bytes_etag(str(path).encode("utf-8"))


def get_media_storage() -> MediaStorage:
    """Return the configured MediaStorage backend (local filesystem or RustFS/S3)."""
    settings = get_settings()
    backend = (settings.EXERCISES_MEDIA_BACKEND or "local").strip().lower()
    if backend in {"s3", "rustfs"}:
        return S3MediaStorage(
            endpoint=settings.MEDIA_S3_ENDPOINT,
            bucket=settings.MEDIA_S3_BUCKET,
            access_key=settings.RUSTFS_ACCESS_KEY,
            secret_key=settings.RUSTFS_SECRET_KEY,
            prefix=settings.MEDIA_S3_PREFIX,
            region=settings.MEDIA_S3_REGION,
        )
    return LocalFileMediaStorage(base_dir=Path(settings.EXERCISES_MEDIA_DIR))
