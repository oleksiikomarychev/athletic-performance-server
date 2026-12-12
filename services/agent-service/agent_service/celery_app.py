from __future__ import annotations

import os
import threading
from contextlib import ExitStack
from typing import Any

from celery import Celery
from celery.signals import before_task_publish, task_failure, task_postrun, task_prerun

from .observability import (
    attach_otel_context,
    flush_observability,
    inject_otel_context,
    observe_span,
    propagate_trace_attributes,
)

DEFAULT_BROKER_URL = "redis://redis:6379/1"
DEFAULT_RESULT_BACKEND = "redis://redis:6379/2"
PLAN_TASK_QUEUE = os.getenv("CELERY_PLAN_QUEUE", "agent.llm")
TOOLS_TASK_QUEUE = os.getenv("CELERY_TOOLS_QUEUE", "agent.tools")

celery_app = Celery(
    "agent_service",
    broker=os.getenv("CELERY_BROKER_URL", DEFAULT_BROKER_URL),
    backend=os.getenv("CELERY_RESULT_BACKEND", DEFAULT_RESULT_BACKEND),
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_default_queue=os.getenv("CELERY_TASK_DEFAULT_QUEUE", PLAN_TASK_QUEUE),
    task_track_started=True,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    task_time_limit=int(os.getenv("CELERY_TASK_TIME_LIMIT", "900")),
    result_expires=int(os.getenv("CELERY_RESULT_EXPIRES", "3600")),
)

celery_app.autodiscover_tasks(["agent_service"])

_TASK_OBSERVABILITY_STATE = threading.local()


def _get_task_stacks() -> dict[str, tuple[ExitStack, Any]]:
    stacks = getattr(_TASK_OBSERVABILITY_STATE, "stacks", None)
    if stacks is None:
        stacks = {}
        _TASK_OBSERVABILITY_STATE.stacks = stacks
    return stacks


@before_task_publish.connect
def _inject_otel_into_celery_headers(headers: dict[str, Any] | None = None, **_: Any) -> None:
    if not isinstance(headers, dict) or "otel_carrier" in headers:
        return
    carrier = inject_otel_context()
    if carrier:
        headers["otel_carrier"] = carrier


@task_prerun.connect
def _start_celery_task_trace(
    task_id: str | None = None,
    task: Any = None,
    args: tuple[Any, ...] | None = None,
    kwargs: dict[str, Any] | None = None,
    **_: Any,
) -> None:
    if not task_id or task is None:
        return
    req = getattr(task, "request", None)
    req_headers = getattr(req, "headers", None) if req is not None else None
    carrier = req_headers.get("otel_carrier") if isinstance(req_headers, dict) else None
    if carrier is None and req is not None:
        carrier = getattr(req, "otel_carrier", None)

    delivery_info = getattr(req, "delivery_info", None) if req is not None else None
    queue_name = delivery_info.get("routing_key") if isinstance(delivery_info, dict) else None
    retries = getattr(req, "retries", 0) if req is not None else 0
    task_kwargs = kwargs if isinstance(kwargs, dict) else {}
    user_id = task_kwargs.get("user_id")
    task_name = getattr(task, "name", "celery.task")
    span_name = f"celery.{task_name}" if not str(task_name).startswith("celery.") else str(task_name)

    stack = ExitStack()
    try:
        stack.enter_context(attach_otel_context(carrier))
        obs = stack.enter_context(
            observe_span(
                span_name,
                as_type="agent",
                input={"task_name": task_name, "kwargs": task_kwargs, "args_count": len(args or ())},
                metadata={
                    "celery_task_id": task_id,
                    "celery_queue": queue_name,
                    "celery_retries": retries,
                },
            )
        )
        stack.enter_context(
            propagate_trace_attributes(
                user_id=str(user_id) if user_id is not None else None,
                session_id=str(task_id),
                tags=[
                    "feature:celery",
                    f"task:{task_name}",
                    f"queue:{queue_name or 'default'}",
                ],
                metadata={
                    "celery_task_id": str(task_id),
                    "celery_task_name": str(task_name),
                    "celery_queue": str(queue_name or ""),
                },
                trace_name=span_name if not carrier else None,
            )
        )
        _get_task_stacks()[str(task_id)] = (stack, obs)
    except Exception:
        stack.close()


@task_failure.connect
def _mark_celery_task_trace_failed(
    task_id: str | None = None,
    exception: BaseException | None = None,
    **_: Any,
) -> None:
    if not task_id:
        return
    entry = _get_task_stacks().get(str(task_id))
    if not entry:
        return
    _, obs = entry
    try:
        obs.update(level="ERROR", status_message=str(exception)[:500] if exception else "task_failed")
    except Exception:
        pass


@task_postrun.connect
def _finish_celery_task_trace(
    task_id: str | None = None,
    state: str | None = None,
    **_: Any,
) -> None:
    if not task_id:
        return
    entry = _get_task_stacks().pop(str(task_id), None)
    if entry is not None:
        stack, obs = entry
        try:
            obs.update(output={"status": state or "UNKNOWN"})
        except Exception:
            pass
        try:
            stack.close()
        except Exception:
            pass
    flush_observability()
