"""Unit and integration tests for agent-service Langfuse/OpenTelemetry observability."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from opentelemetry.sdk.trace.export import SpanExporter
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agent_service.celery_app import (
    _finish_celery_task_trace,
    _inject_otel_into_celery_headers,
    _mark_celery_task_trace_failed,
    _start_celery_task_trace,
)
from agent_service.config import Settings
from agent_service.observability import (
    configure_observability,
    flush_observability,
    format_user_id,
    get_observability_status,
    inject_otel_context,
    is_observability_active,
    mask_sensitive_data,
    observe_span,
    propagate_trace_attributes,
    reset_observability_for_tests,
)
from agent_service.services.conversation_graph import fsm_plan_generator
from agent_service.services.event_dispatcher import EventDispatcher
from agent_service.services.llm_wrapper import generate_structured_output
from agent_service.services.tool_agent import ToolSpec
from agent_service.tasks.plan_tasks import _run_async


class _FakeToolAwareChatModel(BaseChatModel):
    """Minimal LangChain chat model emitting predictable AIMessage responses and usage."""

    responses: list[AIMessage]
    _idx: int = 0

    @property
    def _llm_type(self) -> str:
        return "fake-tool-aware"

    def bind_tools(self, tools: Any, **kwargs: Any) -> _FakeToolAwareChatModel:
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        msg = self.responses[min(self._idx, len(self.responses) - 1)]
        self._idx += 1
        return ChatResult(generations=[ChatGeneration(message=msg)])


@pytest.fixture(autouse=True)
def _reset_obs():
    reset_observability_for_tests()
    yield
    reset_observability_for_tests()


def _init_in_memory_langfuse(*, mask_io: bool = False, user_hash_secret: str = "") -> InMemorySpanExporter:
    exporter = InMemorySpanExporter()
    cfg = Settings(
        LANGFUSE_ENABLED=True,
        LANGFUSE_PUBLIC_KEY="pk-test-local",
        LANGFUSE_SECRET_KEY="sk-test-local",
        LANGFUSE_BASE_URL="http://localhost:3001",
        LANGFUSE_MASK_IO=mask_io,
        LANGFUSE_USER_ID_HASH_SECRET=user_hash_secret,
        APP_ENV="test",
    )
    with patch("agent_service.observability.get_settings", return_value=cfg):
        client = configure_observability(settings=cfg, span_exporter=exporter, force_reinit=True)
        assert client is not None
    return exporter


def test_observability_disabled_mode_makes_no_network_calls():
    cfg = Settings(
        LANGFUSE_ENABLED=False,
        LANGFUSE_PUBLIC_KEY="",
        LANGFUSE_SECRET_KEY="",
        APP_ENV="test",
    )
    with patch("agent_service.observability.get_settings", return_value=cfg):
        client = configure_observability(settings=cfg, force_reinit=True)
        assert client is None
        assert is_observability_active() is False
        assert get_observability_status()["status"] == "disabled"
        with observe_span("noop-test", input={"x": 1}) as obs:
            obs.update(output={"ok": True})
        assert inject_otel_context() == {}


def test_observability_fail_open_when_exporter_raises():
    class _BrokenExporter(SpanExporter):
        def export(self, spans):
            raise RuntimeError("collector unreachable")

        def shutdown(self):
            return None

    cfg = Settings(
        LANGFUSE_ENABLED=True,
        LANGFUSE_PUBLIC_KEY="pk-test-broken",
        LANGFUSE_SECRET_KEY="sk-test-broken",
        APP_ENV="test",
    )
    with patch("agent_service.observability.get_settings", return_value=cfg):
        client = configure_observability(settings=cfg, span_exporter=_BrokenExporter(), force_reinit=True)
        assert client is not None
        with (
            observe_span("resilient-op", input={"msg": "hi"}) as obs,
            propagate_trace_attributes(user_id="user-1", session_id="sess-1", tags=["feature:test"]),
        ):
            obs.update(output="still works")
        client.flush()


def test_mask_sensitive_data_and_user_pseudonymization():
    cfg = Settings(LANGFUSE_MASK_IO=False, LANGFUSE_USER_ID_HASH_SECRET="secret-salt")
    with patch("agent_service.observability.get_settings", return_value=cfg):
        masked = mask_sensitive_data(
            data={
                "token": "raw-firebase-token",
                "headers": {"X-Internal-Secret": "super-secret", "Authorization": "Bearer abc.def.ghi"},
                "note": "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig_value_here",
                "nested": [{"api_key": "12345"}, {"safe": "hello"}],
                "binary": b"\x89PNG\r\n",
            }
        )
        assert masked["token"] == "[REDACTED]"
        assert masked["headers"]["X-Internal-Secret"] == "[REDACTED]"
        assert masked["headers"]["Authorization"] == "[REDACTED]"
        assert masked["note"] == "[REDACTED_JWT]"
        assert masked["nested"][0]["api_key"] == "[REDACTED]"
        assert masked["nested"][1]["safe"] == "hello"
        assert masked["binary"] == "<bytes:6>"

        pseudo_a = format_user_id("firebase-uid-1", settings=cfg)
        pseudo_b = format_user_id("firebase-uid-1", settings=cfg)
        assert pseudo_a is not None and pseudo_a.startswith("u_")
        assert pseudo_a == pseudo_b
        assert "firebase-uid-1" not in pseudo_a


@pytest.mark.asyncio
async def test_ws_chat_turn_with_tool_agent_creates_nested_trace():
    exporter = _init_in_memory_langfuse()
    cfg = Settings(
        LANGFUSE_ENABLED=True,
        LANGFUSE_PUBLIC_KEY="pk-test-local",
        LANGFUSE_SECRET_KEY="sk-test-local",
        APP_ENV="test",
    )

    async def _tool_handler(args: dict[str, Any]) -> dict[str, Any]:
        return {"summary": {"workouts_matched": 2, "sets_modified": 4}, "mode": "preview"}

    fake_llm = _FakeToolAwareChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[{"name": "applied_plan_mass_edit", "args": {"instructions": "add 1 set"}, "id": "call_1"}],
            ),
            AIMessage(
                content="Preview ready",
                usage_metadata={"input_tokens": 120, "output_tokens": 25, "total_tokens": 145},
            ),
        ]
    )

    dispatcher = EventDispatcher(logger=MagicMock(), get_active_applied_plan_id=AsyncMock(return_value=42))
    websocket = MagicMock()
    websocket.send_json = AsyncMock()

    from agent_service.services.quota_service import AgentEntitlementSnapshot

    entitlement_snap = AgentEntitlementSnapshot(
        user_id="user-abc",
        ai_plan="ai_subscribe",
        has_unlimited_ai=True,
        free_ai_limits={},
        paid_ai_fair_use_limits={"chat_messages_per_month": 1000},
    )

    with (
        patch("agent_service.observability.get_settings", return_value=cfg),
        patch(
            "agent_service.services.quota_service.fetch_entitlement_snapshot",
            new=AsyncMock(return_value=entitlement_snap),
        ),
        patch("agent_service.services.tool_agent.get_chat_llm", return_value=fake_llm),
        patch.object(
            dispatcher.plain_chat_handler.screen_tools_builder,
            "build",
            new=AsyncMock(
                return_value=MagicMock(
                    tools=[
                        ToolSpec(
                            name="applied_plan_mass_edit",
                            description="Mass edit active plan",
                            parameters_schema={"type": "object", "properties": {}},
                            handler=_tool_handler,
                        )
                    ],
                    arguments_prompt="Screen: active_plan. User: add 1 set",
                    active_applied_plan_id=42,
                )
            ),
        ),
    ):
        await dispatcher.dispatch(
            data={"type": "message", "content": "add 1 set"},
            websocket=websocket,
            session_id="ws-sess-123",
            user_id="user-abc",
            chat_state=None,
            fsm_state=None,
            session_context={"screen": "active_plan", "applied_plan_id": 42},
            mode="chat",
        )

    from agent_service.observability import flush_observability

    flush_observability()
    spans = exporter.get_finished_spans()
    names = {s.name for s in spans}
    assert "ws-chat-turn" in names
    assert "screen-tools-build" in names
    assert "tool-calling-agent" in names
    assert "tool-result-dispatch" in names

    trace_ids = {s.context.trace_id for s in spans}
    assert len(trace_ids) == 1

    root = next(s for s in spans if s.name == "ws-chat-turn")
    assert root.attributes.get("user.id") == "user-abc"
    assert root.attributes.get("session.id") == "ws-sess-123"
    assert root.attributes.get("langfuse.observation.type") == "span"
    agent_span = next(s for s in spans if s.name == "tool-calling-agent")
    assert agent_span.attributes.get("langfuse.observation.type") == "agent"


@pytest.mark.asyncio
async def test_structured_output_error_recorded_on_span():
    exporter = _init_in_memory_langfuse()
    cfg = Settings(
        LANGFUSE_ENABLED=True,
        LANGFUSE_PUBLIC_KEY="pk-test-local",
        LANGFUSE_SECRET_KEY="sk-test-local",
        APP_ENV="test",
    )
    bad_llm = _FakeToolAwareChatModel(responses=[AIMessage(content="not-valid-json")])

    with (
        patch("agent_service.observability.get_settings", return_value=cfg),
        patch("agent_service.services.llm_wrapper.get_chat_llm", return_value=bad_llm),
        pytest.raises(Exception),
    ):
        await generate_structured_output(
            prompt="Generate JSON",
            response_schema={"type": "object", "required": ["a"]},
            provider="gemini",
            model="gemini-2.5-flash-lite",
        )

    flush_observability()
    spans = exporter.get_finished_spans()
    chain_span = next(s for s in spans if s.name == "structured-llm-call")
    assert chain_span.attributes.get("langfuse.observation.level") == "ERROR"


@pytest.mark.asyncio
async def test_fsm_plan_generator_sync_llm_nests_inside_agent_span():
    exporter = _init_in_memory_langfuse()
    cfg = Settings(
        LANGFUSE_ENABLED=True,
        LANGFUSE_PUBLIC_KEY="pk-test-local",
        LANGFUSE_SECRET_KEY="sk-test-local",
        APP_ENV="test",
    )
    fake_llm = _FakeToolAwareChatModel(
        responses=[
            AIMessage(content='{"goals": ["strength"]}'),
            AIMessage(content="VERDICT: INCOMPLETE\nMISSING: frequency\nNEXT_QUESTION: How many days per week?"),
        ]
    )
    with (
        patch("agent_service.observability.get_settings", return_value=cfg),
        patch("agent_service.services.conversation_graph.get_chat_llm", return_value=fake_llm),
    ):
        reply, done, _state = await fsm_plan_generator("I want to get stronger", user_id="fsm-user-1")

    assert done is False
    assert "days" in reply.lower()
    flush_observability()
    spans = exporter.get_finished_spans()
    names = {s.name for s in spans}
    assert "fsm-plan-turn" in names
    assert "fsm-extract-user-data" in names
    assert "fsm-check-state-complete" in names
    assert len({s.context.trace_id for s in spans}) == 1


def test_celery_otel_propagation_and_backward_compatibility():
    exporter = _init_in_memory_langfuse()
    cfg = Settings(
        LANGFUSE_ENABLED=True,
        LANGFUSE_PUBLIC_KEY="pk-test-local",
        LANGFUSE_SECRET_KEY="sk-test-local",
        APP_ENV="test",
    )

    with patch("agent_service.observability.get_settings", return_value=cfg):
        # 1. Producer creates span and injects headers into Celery message
        headers: dict[str, Any] = {}
        with (
            observe_span("http-plan-generation-enqueue", as_type="span", input={"goals": ["strength"]}),
            propagate_trace_attributes(user_id="user-77"),
        ):
            _inject_otel_into_celery_headers(headers=headers)

        assert "otel_carrier" in headers
        assert "traceparent" in headers["otel_carrier"]

        # 2. Worker extracts headers and executes child task with _run_async + ThreadPoolExecutor
        fake_task = MagicMock()
        fake_task.name = "agent.generate_plan"
        fake_task.request.headers = headers
        fake_task.request.delivery_info = {"routing_key": "agent.llm"}
        fake_task.request.retries = 0

        async def _inner_async():
            with observe_span("staged-plan-generation", as_type="agent", input={"step": 1}):
                return "ok"

        async def _run_inside_loop():
            return _run_async(_inner_async())

        _start_celery_task_trace(task_id="task-1", task=fake_task, args=(), kwargs={"user_id": "user-77"})
        assert asyncio.run(_run_inside_loop()) == "ok"
        _finish_celery_task_trace(task_id="task-1", state="SUCCESS")

        # 3. Backward compatibility: worker receives task without otel_carrier
        legacy_task = MagicMock()
        legacy_task.name = "agent.mass_edit.direct"
        legacy_task.request.headers = {}
        legacy_task.request.delivery_info = {"routing_key": "agent.tools"}
        legacy_task.request.retries = 0

        _start_celery_task_trace(task_id="task-legacy", task=legacy_task, args=(), kwargs={"user_id": "user-88"})
        _mark_celery_task_trace_failed(task_id="task-legacy", exception=RuntimeError("downstream 503"))
        _finish_celery_task_trace(task_id="task-legacy", state="FAILURE")

    spans = exporter.get_finished_spans()
    producer = next(s for s in spans if s.name == "http-plan-generation-enqueue")
    worker = next(s for s in spans if s.name == "celery.agent.generate_plan")
    inner = next(s for s in spans if s.name == "staged-plan-generation")
    legacy = next(s for s in spans if s.name == "celery.agent.mass_edit.direct")

    assert worker.context.trace_id == producer.context.trace_id
    assert inner.context.trace_id == producer.context.trace_id
    assert legacy.context.trace_id != producer.context.trace_id
    assert legacy.attributes.get("langfuse.observation.level") == "ERROR"
