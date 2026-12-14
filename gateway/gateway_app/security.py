"""Gateway perimeter security helpers: trusted UID extraction, header allowlisting, and proxy path validation."""

from __future__ import annotations

import posixpath
from urllib.parse import unquote

from fastapi import HTTPException, Request, status

_ALLOWED_FORWARD_HEADERS: frozenset[str] = frozenset(
    {
        "traceparent",
        "x-request-id",
        "content-type",
        "accept",
        "accept-language",
        "idempotency-key",
    }
)

_FORBIDDEN_FORWARD_HEADERS: frozenset[str] = frozenset(
    {
        "x-user-id",
        "x-internal-secret",
        "authorization",
    }
)


def get_authenticated_uid(request: Request) -> str:
    """Return the verified user UID set by FirebaseAuthMiddleware on request.state.user."""
    user = getattr(request.state, "user", None)
    uid = user.get("uid") if isinstance(user, dict) else None
    if not uid or not str(uid).strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    return str(uid)


def forward_headers(request: Request) -> dict[str, str]:
    """Build upstream HTTP headers using an explicit allowlist and trusted X-User-Id.

    Client-supplied X-User-Id, X-Internal-Secret, and Authorization headers are
    always stripped (case-insensitively) and never forwarded.
    """
    forwarded: dict[str, str] = {}
    seen_lower: set[str] = set()

    for key, value in request.headers.items():
        lower_key = key.lower()
        if lower_key in _FORBIDDEN_FORWARD_HEADERS or lower_key not in _ALLOWED_FORWARD_HEADERS:
            continue
        if lower_key in seen_lower:
            continue
        seen_lower.add(lower_key)
        forwarded[key] = value

    user = getattr(request.state, "user", None)
    if isinstance(user, dict):
        uid = user.get("uid")
        if uid and str(uid).strip():
            forwarded["X-User-Id"] = str(uid)

    return forwarded


def validate_proxy_path(raw_path: str, allowed_prefix: str) -> str:
    """Validate and normalize a dynamic proxy path inside an allowed upstream prefix.

    Rejects dot-segments (`.` / `..`), encoded dot/slash/backslash/NUL sequences
    (`%2e`, `%2f`, `%5c`, `%00`), backslashes, `?`, `#`, control characters,
    prefix escapes, and any resolution targeting `/internal` or `/internal/*`.
    """
    if not isinstance(raw_path, str):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid proxy path")

    normalized_prefix = "/" + allowed_prefix.strip("/")
    if normalized_prefix == "/":
        raise ValueError("allowed_prefix must be a non-empty path prefix")

    candidates = [raw_path]
    current = raw_path
    for _ in range(5):
        decoded = unquote(current)
        if decoded == current:
            break
        candidates.append(decoded)
        current = decoded

    for candidate in candidates:
        lowered = candidate.lower()
        if "%2e" in lowered or "%2f" in lowered or "%5c" in lowered or "%00" in lowered:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid proxy path")
        if "\\" in candidate or "?" in candidate or "#" in candidate:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid proxy path")
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in candidate):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid proxy path")
        if ".." in candidate:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid proxy path")
        if any(seg in {".", ".."} for seg in candidate.split("/")):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid proxy path")

    final_decoded = candidates[-1]
    if not final_decoded:
        return normalized_prefix

    has_trailing_slash = final_decoded.endswith("/")
    relative = final_decoded.lstrip("/")
    if not relative:
        return f"{normalized_prefix}/"

    combined = f"{normalized_prefix}/{relative}"
    normalized = posixpath.normpath(combined)

    if normalized == "/internal" or normalized.startswith("/internal/"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access to internal paths is forbidden",
        )
    if normalized != normalized_prefix and not normalized.startswith(f"{normalized_prefix}/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Proxy path escapes allowed prefix",
        )

    if has_trailing_slash and not normalized.endswith("/"):
        normalized = f"{normalized}/"
    return normalized


def validate_path_segment(segment: str) -> str:
    """Validate a single dynamic path segment (e.g. uid, user_id, task_id, session_id)."""
    if not isinstance(segment, str) or not segment:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid path parameter")

    candidates = [segment]
    current = segment
    for _ in range(5):
        decoded = unquote(current)
        if decoded == current:
            break
        candidates.append(decoded)
        current = decoded

    for candidate in candidates:
        if "/" in candidate:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid path parameter")

    validated = validate_proxy_path(segment, "/_segment")
    return validated.removeprefix("/_segment/")
