"""Langfuse v3+ / OpenTelemetry observability helpers for agent-service."""

from __future__ import annotations

import contextvars
import hashlib
import hmac
import os
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

import structlog
from asgi_correlation_id.context import correlation_id
from opentelemetry import context as otel_context
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from .config import Settings, get_settings

logger = structlog.get_logger(__name__)

_SECRET_KEY_MARKERS = (
    "token",
    "secret",
    "password",
    "api_key",
    "apikey",
    "authorization",
    "x-internal-secret",
    "firebase",
    "credential",
    "private_key",
)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_PROPAGATOR = TraceContextTextMapPropagator()
_TURN_OUTPUTS: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar("langfuse_turn_outputs", default=None)

_client: Any = None
_client_initialized = False
_degraded_reason: str | None = None


class _NoOpObservation:
    """Fallback observation handle used when observability is disabled or degraded."""

    def update(self, **_: Any) -> _NoOpObservation:
        return self

    def update_trace(self, **_: Any) -> _NoOpObservation:
        return self


def _redact_string(value: str) -> str:
    redacted = _BEARER_RE.sub(r"\1[REDACTED]", value)
    return _JWT_RE.sub("[REDACTED_JWT]", redacted)


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in _SECRET_KEY_MARKERS)


def _mask_recursive(value: Any, *, mask_io: bool, depth: int = 0) -> Any:
    if depth > 12:
        return "[MAX_DEPTH]"
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return "[MASKED]" if mask_io else _redact_string(value)
    if isinstance(value, bytes | bytearray):
        return f"<bytes:{len(value)}>"
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _is_sensitive_key(key_str):
                out[key_str] = "[REDACTED]"
            else:
                out[key_str] = _mask_recursive(v, mask_io=mask_io, depth=depth + 1)
        return out
    if isinstance(value, list | tuple | set):
        return [_mask_recursive(item, mask_io=mask_io, depth=depth + 1) for item in value]
    return "[MASKED]" if mask_io else _redact_string(str(value))


def mask_sensitive_data(*, data: Any, **_: Any) -> Any:
    """Mask secrets, tokens, and optionally raw I/O payloads before telemetry export."""
    settings = get_settings()
    return _mask_recursive(data, mask_io=bool(settings.LANGFUSE_MASK_IO))


def sanitize_payload(payload: Any) -> Any:
    """Public helper to sanitize input/output/metadata dictionaries safely."""
    return mask_sensitive_data(data=payload)


def format_user_id(user_id: str | None, *, settings: Settings | None = None) -> str | None:
    """Normalize or HMAC-pseudonymize user_id according to privacy settings."""
    if not user_id:
        return None
    raw = str(user_id).strip()
    if not raw:
        return None
    cfg = settings or get_settings()
    secret = (cfg.LANGFUSE_USER_ID_HASH_SECRET or "").strip()
    if not secret:
        return raw
    digest = hmac.new(secret.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"u_{digest[:24]}"


def _sync_langfuse_env(cfg: Settings) -> None:
    """Ensure Langfuse SDK and OTel service name env vars reflect Settings before client init."""
    if not (os.environ.get("OTEL_SERVICE_NAME") or "").strip():
        os.environ["OTEL_SERVICE_NAME"] = os.getenv("SERVICE_NAME") or "agent-service"
    if cfg.LANGFUSE_PUBLIC_KEY:
        os.environ.setdefault("LANGFUSE_PUBLIC_KEY", cfg.LANGFUSE_PUBLIC_KEY)
    if cfg.LANGFUSE_SECRET_KEY:
        os.environ.setdefault("LANGFUSE_SECRET_KEY", cfg.LANGFUSE_SECRET_KEY)
    if cfg.LANGFUSE_BASE_URL:
        os.environ.setdefault("LANGFUSE_BASE_URL", cfg.LANGFUSE_BASE_URL)


def configure_observability(
    *,
    settings: Settings | None = None,
    span_exporter: Any = None,
    force_reinit: bool = False,
) -> Any | None:
    """Lazily initialize the Langfuse OTel client in fail-open mode."""
    global _client, _client_initialized, _degraded_reason

    if _client_initialized and not force_reinit:
        return _client

    cfg = settings or get_settings()
    if not cfg.langfuse_enabled and span_exporter is None:
        _client = None
        _client_initialized = True
        _degraded_reason = None
        return None

    if (not cfg.LANGFUSE_PUBLIC_KEY or not cfg.LANGFUSE_SECRET_KEY) and span_exporter is None:
        _client = None
        _client_initialized = True
        _degraded_reason = None
        return None

    try:
        _sync_langfuse_env(cfg)
        from langfuse import Langfuse

        init_kwargs: dict[str, Any] = {
            "public_key": cfg.LANGFUSE_PUBLIC_KEY or "test-public-key",
            "secret_key": cfg.LANGFUSE_SECRET_KEY or "test-secret-key",
            "base_url": cfg.LANGFUSE_BASE_URL,
            "tracing_enabled": True,
            "environment": cfg.APP_ENV,
            "sample_rate": cfg.langfuse_sample_rate,
            "mask": mask_sensitive_data,
            "timeout": max(1, int(round(cfg.langfuse_flush_timeout_seconds))),
        }
        if span_exporter is not None:
            init_kwargs["span_exporter"] = span_exporter

        _client = Langfuse(**init_kwargs)
        _client_initialized = True
        _degraded_reason = None
        logger.info(
            "langfuse_observability_configured",
            base_url=cfg.LANGFUSE_BASE_URL,
            environment=cfg.APP_ENV,
            sample_rate=cfg.langfuse_sample_rate,
            mask_io=cfg.LANGFUSE_MASK_IO,
        )
        return _client
    except Exception as exc:  # pragma: no cover - fail-open safety net
        _client = None
        _client_initialized = True
        _degraded_reason = str(exc)
        logger.warning("langfuse_observability_init_failed", error=str(exc))
        return None


def reset_observability_for_tests() -> None:
    """Reset cached client state between isolated unit tests."""
    global _client, _client_initialized, _degraded_reason
    if _client is not None:
        try:
            _client.shutdown()
        except Exception:
            pass
    try:
        from langfuse._client.resource_manager import LangfuseResourceManager

        LangfuseResourceManager.reset()
    except Exception:
        pass
    _client = None
    _client_initialized = False
    _degraded_reason = None


def get_langfuse_client() -> Any | None:
    """Return initialized Langfuse client or None when disabled/degraded."""
    if not _client_initialized:
        return configure_observability()
    return _client


def is_observability_active() -> bool:
    """Return True when Langfuse client is initialized and active."""
    return get_langfuse_client() is not None


def get_observability_status() -> dict[str, Any]:
    """Return explicit readiness mode (disabled / degraded / ready) without raising."""
    cfg = get_settings()
    if not cfg.langfuse_enabled:
        return {"status": "disabled", "base_url": cfg.LANGFUSE_BASE_URL}
    client = get_langfuse_client()
    if client is None:
        return {
            "status": "degraded",
            "base_url": cfg.LANGFUSE_BASE_URL,
            "reason": _degraded_reason or "client_unavailable",
        }
    return {"status": "ready", "base_url": cfg.LANGFUSE_BASE_URL}


def create_langchain_callback_handler() -> Any | None:
    """Create a LangChain CallbackHandler bound to the active OTel context, or None."""
    if not is_observability_active():
        return None
    try:
        from langfuse.langchain import CallbackHandler

        return CallbackHandler()
    except Exception as exc:  # pragma: no cover - fail-open
        logger.warning("langfuse_callback_handler_failed", error=str(exc))
        return None


def build_langchain_config(extra_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a LangChain runnable config with Langfuse CallbackHandler attached if active."""
    config = dict(extra_config) if extra_config else {}
    handler = create_langchain_callback_handler()
    if handler is not None:
        callbacks = list(config.get("callbacks") or [])
        callbacks.append(handler)
        config["callbacks"] = callbacks
    return config


@contextmanager
def observe_span(
    name: str,
    *,
    as_type: str = "span",
    input: Any = None,
    metadata: Mapping[str, Any] | None = None,
    model: str | None = None,
    model_parameters: dict[str, Any] | None = None,
) -> Iterator[Any]:
    """Fail-open context manager creating a Langfuse observation with explicit type."""
    client = get_langfuse_client()
    if client is None:
        yield _NoOpObservation()
        return

    kwargs: dict[str, Any] = {"name": name, "as_type": as_type}
    if input is not None:
        kwargs["input"] = sanitize_payload(input)
    if metadata:
        kwargs["metadata"] = sanitize_payload(dict(metadata))
    if model is not None:
        kwargs["model"] = model
    if model_parameters:
        kwargs["model_parameters"] = sanitize_payload(model_parameters)

    try:
        cm = client.start_as_current_observation(**kwargs)
        obs = cm.__enter__()
    except Exception as exc:  # pragma: no cover - fail-open
        logger.warning("langfuse_span_start_failed", span_name=name, error=str(exc))
        yield _NoOpObservation()
        return

    try:
        yield obs
    except Exception as exc:
        try:
            obs.update(level="ERROR", status_message=str(exc)[:500])
        except Exception:
            pass
        raise
    finally:
        try:
            cm.__exit__(None, None, None)
        except Exception as exc:  # pragma: no cover - fail-open
            logger.warning("langfuse_span_exit_failed", span_name=name, error=str(exc))


@contextmanager
def propagate_trace_attributes(
    *,
    user_id: str | None = None,
    session_id: str | None = None,
    tags: Sequence[str] | None = None,
    metadata: Mapping[str, Any] | None = None,
    trace_name: str | None = None,
) -> Iterator[None]:
    """Propagate trace-level attributes (user, session, tags, correlation_id) fail-open."""
    client = get_langfuse_client()
    if client is None:
        yield
        return

    try:
        from langfuse import propagate_attributes

        merged_metadata: dict[str, Any] = {}
        cid = correlation_id.get(None)
        if cid:
            merged_metadata["correlation_id"] = str(cid)
        if metadata:
            for k, v in metadata.items():
                if v is not None:
                    merged_metadata[str(k)] = v

        kwargs: dict[str, Any] = {}
        formatted_uid = format_user_id(user_id)
        if formatted_uid:
            kwargs["user_id"] = formatted_uid
        if session_id:
            kwargs["session_id"] = str(session_id)
        if tags:
            cleaned_tags = [str(t) for t in tags if t]
            if cleaned_tags:
                kwargs["tags"] = cleaned_tags
        if merged_metadata:
            kwargs["metadata"] = {
                str(k): str(v) if not isinstance(v, str) else v for k, v in sanitize_payload(merged_metadata).items()
            }
        if trace_name:
            kwargs["trace_name"] = trace_name

        cm = propagate_attributes(**kwargs)
        cm.__enter__()
    except Exception as exc:  # pragma: no cover - fail-open
        logger.warning("langfuse_propagate_failed", error=str(exc))
        yield
        return

    try:
        yield
    finally:
        try:
            cm.__exit__(None, None, None)
        except Exception as exc:  # pragma: no cover - fail-open
            logger.warning("langfuse_propagate_exit_failed", error=str(exc))


def inject_otel_context() -> dict[str, str]:
    """Inject active W3C OpenTelemetry trace context into a carrier dictionary."""
    if not is_observability_active():
        return {}
    carrier: dict[str, str] = {}
    try:
        _PROPAGATOR.inject(carrier)
    except Exception as exc:  # pragma: no cover
        logger.warning("otel_context_inject_failed", error=str(exc))
    return carrier


@contextmanager
def attach_otel_context(carrier: Mapping[str, Any] | None) -> Iterator[None]:
    """Attach an extracted W3C OpenTelemetry parent context if present in carrier."""
    if not carrier or not isinstance(carrier, Mapping):
        yield
        return
    str_carrier = {str(k): str(v) for k, v in carrier.items() if v is not None}
    if "traceparent" not in str_carrier:
        yield
        return
    token = None
    try:
        ctx = _PROPAGATOR.extract(carrier=str_carrier)
        token = otel_context.attach(ctx)
    except Exception as exc:  # pragma: no cover
        logger.warning("otel_context_extract_failed", error=str(exc))
        token = None
    try:
        yield
    finally:
        if token is not None:
            try:
                otel_context.detach(token)
            except Exception:
                pass


def flush_observability() -> None:
    """Flush buffered spans/observations to Langfuse in fail-open mode."""
    client = _client if _client_initialized else None
    if client is None:
        return
    try:
        client.flush()
    except Exception as exc:  # pragma: no cover - fail-open
        global _degraded_reason
        _degraded_reason = str(exc)
        logger.warning("langfuse_flush_failed", error=str(exc))


@contextmanager
def capture_turn_outputs() -> Iterator[list[str]]:
    """Collect assistant replies emitted during a single conversation turn."""
    collected: list[str] = []
    token = _TURN_OUTPUTS.set(collected)
    try:
        yield collected
    finally:
        _TURN_OUTPUTS.reset(token)


def record_turn_output(text: str | None) -> None:
    """Record an assistant output message for the active conversation turn."""
    if not text:
        return
    collected = _TURN_OUTPUTS.get()
    if collected is not None:
        collected.append(str(text))
