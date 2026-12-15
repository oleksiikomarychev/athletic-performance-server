"""Router for training plan generation tasks in agent-service."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import structlog
from fastapi import APIRouter, Depends

from backend_common.celery_utils import build_task_status_response, enqueue_task

from ..celery_app import celery_app
from ..dependencies import get_current_user_id
from ..observability import observe_span, propagate_trace_attributes
from ..schemas.task_responses import TaskStatusResponse, TaskSubmissionResponse
from ..schemas.user_data import UserDataInput
from ..services.quota_service import check_and_consume_ai_quota_http
from ..tasks.plan_tasks import (
    generate_plan_task,
    generate_plan_with_rationale_task,
    generate_plan_with_summary_task,
)

router = APIRouter()
logger = structlog.get_logger(__name__)


def _submit_task(task_fn: Callable[..., Any], user_data: UserDataInput, user_id: str) -> TaskSubmissionResponse:
    task_name = getattr(task_fn, "name", getattr(task_fn, "__name__", "training_plan"))
    with (
        observe_span(
            "http-plan-generation-enqueue",
            as_type="span",
            input={"task_name": task_name, "goals": user_data.goals},
            metadata={"task_name": task_name},
        ) as span,
        propagate_trace_attributes(
            user_id=user_id,
            tags=["feature:plan_generation", "transport:http_celery"],
            metadata={"task_name": task_name},
            trace_name="http-plan-generation-enqueue",
        ),
    ):
        payload = enqueue_task(
            task_fn,
            logger=logger,
            log_event="training_plan_task_enqueued",
            task_kwargs={
                "user_data": user_data.model_dump(mode="json"),
                "user_id": user_id,
            },
            log_extra={
                "user_id": user_id,
            },
        )
        span.update(output=payload)
        return TaskSubmissionResponse(**payload)


@router.post("/generate-plan/", response_model=TaskSubmissionResponse)
async def generate_plan(
    user_data: UserDataInput,
    user_id: str = Depends(get_current_user_id),
) -> TaskSubmissionResponse:
    """Enqueue a training plan generation Celery task."""
    await check_and_consume_ai_quota_http(user_id, "plan_generation")
    return _submit_task(generate_plan_task, user_data, user_id)


@router.post("/generate-plan-with-rationale/", response_model=TaskSubmissionResponse)
async def generate_plan_with_rationale(
    user_data: UserDataInput,
    user_id: str = Depends(get_current_user_id),
) -> TaskSubmissionResponse:
    """Enqueue a training plan generation with rationale Celery task."""
    await check_and_consume_ai_quota_http(user_id, "plan_generation")
    return _submit_task(generate_plan_with_rationale_task, user_data, user_id)


@router.post("/generate-plan-with-summary/", response_model=TaskSubmissionResponse)
async def generate_plan_with_summary(
    user_data: UserDataInput,
    user_id: str = Depends(get_current_user_id),
) -> TaskSubmissionResponse:
    """Enqueue a training plan generation with summary Celery task."""
    await check_and_consume_ai_quota_http(user_id, "plan_generation")
    return _submit_task(generate_plan_with_summary_task, user_data, user_id)


@router.get("/tasks/{task_id}", response_model=TaskStatusResponse)
async def get_training_plan_task_status(task_id: str) -> TaskStatusResponse:
    """Retrieve current Celery execution status of a training plan generation task."""
    return build_task_status_response(
        task_id=task_id,
        celery_app=celery_app,
        response_model=TaskStatusResponse,
    )
