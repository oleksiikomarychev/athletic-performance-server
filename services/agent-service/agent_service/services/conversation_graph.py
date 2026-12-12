import json
import logging
import re
import time
from collections import deque
from enum import Enum
from typing import Any

try:
    import json5  # type: ignore
except ImportError:  # pragma: no cover
    json5 = None  # type: ignore
from google.api_core.exceptions import ResourceExhausted
from langchain_core.messages import HumanMessage, SystemMessage

from ..config import Settings
from ..observability import build_langchain_config, observe_span
from ..prompts.conversation import (
    EXTRACT_USER_DATA_SYSTEM_PROMPT,
    build_state_completion_system_prompt,
    build_validation_system_prompt,
    get_state_requirements,
    get_state_system_prompt,
)
from ..schemas.training_plans import TrainingPlan
from ..schemas.user_data import UserDataInput
from ..services.plans_service import save_plan_to_plans_service
from .langchain_runtime import get_chat_llm
from .plan_generation import (
    generate_training_plan_with_summary,
)

settings = Settings()


def validate(value, schema: dict) -> bool:
    try:
        if "enum" in schema:
            return value in schema["enum"]

        expected_type = schema.get("type")
        if expected_type == "string":
            if not isinstance(value, str):
                return False
            pattern = schema.get("pattern")
            if pattern is not None:
                return re.search(pattern, value) is not None
            return True

        if expected_type == "object":
            if not isinstance(value, dict):
                return False
            properties = schema.get("properties", {})
            for key, prop in properties.items():
                if key not in value:
                    return False
                prop_type = prop.get("type")
                if prop_type == "number" and not isinstance(value[key], int | float):
                    return False
            return True
    except (TypeError, ValueError, KeyError):
        return False


class ConversationState(Enum):
    COLLECT_GOALS = "collect_goals"
    COLLECT_CONSTRAINTS = "collect_constraints"
    COLLECT_PREFERENCES = "collect_preferences"
    GENERATE = "generate"


_GOAL_MARKERS: dict[str, tuple[str, ...]] = {
    "weight_loss": ("weight", "fat loss", "сброс", "похуд"),
    "strength": (
        "strength",
        "power",
        "powerlifting",
        "stronger",
        "1rm",
        "one-rep",
        "bench",
        "press",
        "deadlift",
        "squat",
        "жим",
        "присед",
        "станов",
        "тяга",
        "сил",
        "увелич",
        "повысить",
    ),
    "endurance": ("endurance", "cardio", "run", "вынослив", "кардио", "бег"),
    "muscle_definition": (
        "muscle",
        "definition",
        "hypertrophy",
        "гипертроф",
        "масса",
        "мышц",
        "набор",
    ),
    "general_fitness": ("general", "fitness", "здоров", "форм"),
}


class AutonomyManager:
    def __init__(self):
        self.llm = get_chat_llm(temperature=0.9)
        self.last_missing_requirements: list[str] = []
        self.last_followup_question: str | None = None
        self.validation_warnings: list[str] = []

    def _canonicalize_goals(self, goals: list[str] | None) -> list[str] | None:
        if not goals:
            return None
        result: list[str] = []
        for g in goals:
            if not isinstance(g, str):
                continue
            gl = g.strip().lower()
            for canon, markers in _GOAL_MARKERS.items():
                if any(m in gl for m in markers):
                    if canon not in result:
                        result.append(canon)
                    break
        return result or None

    def _merge_lists(self, a: list[str] | None, b: list[str] | None) -> list[str]:
        out: list[str] = []
        for lst in (a or []), (b or []):
            for v in lst:
                if isinstance(v, str):
                    vv = v.strip()
                    if vv and vv not in out:
                        out.append(vv)
        return out

    def _loads_relaxed(self, text: str) -> dict:
        def attempt(payload: str) -> dict | None:
            try:
                obj = json.loads(payload)
                return obj if isinstance(obj, dict) else None
            except json.JSONDecodeError:
                if json5 is not None:
                    try:
                        obj = json5.loads(payload)
                        return obj if isinstance(obj, dict) else None
                    except Exception:
                        return None
                return None

        parsed = attempt(text)
        if isinstance(parsed, dict):
            return parsed

        m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text, re.IGNORECASE)
        if m:
            parsed = attempt(m.group(1))
            if isinstance(parsed, dict):
                return parsed

        start = text.find("{")
        if start != -1:
            depth = 0
            for i in range(start, len(text)):
                ch = text[i]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        candidate = text[start : i + 1]
                        parsed = attempt(candidate)
                        if isinstance(parsed, dict):
                            return parsed
                        break
        return {}

    def extract_user_data(self, user_text: str) -> dict:
        prompt = [
            SystemMessage(content=EXTRACT_USER_DATA_SYSTEM_PROMPT),
            HumanMessage(content=user_text),
        ]
        extracted: dict = {}
        with observe_span("fsm-extract-user-data", as_type="chain", input={"user_text": user_text}) as span:
            try:
                resp = self.llm.invoke(prompt, config=build_langchain_config())
                content = resp.content if isinstance(resp.content, str) else str(resp.content)
                extracted = self._loads_relaxed(content)
                if not isinstance(extracted, dict):
                    extracted = {}
            except Exception as exc:
                logging.exception("LLM error in extract_user_data: %s", exc)
                span.update(level="ERROR", status_message=str(exc)[:300])
                extracted = {}

            merged: dict = dict(extracted)

            canonical_goals = self._canonicalize_goals(merged.get("goals"))
            if canonical_goals is not None:
                merged["goals"] = canonical_goals
            else:
                merged.pop("goals", None)

            notes_prev = str(merged.get("notes") or "").strip()
            if user_text and user_text not in notes_prev:
                merged["notes"] = (notes_prev + (" | " if notes_prev else "") + user_text).strip()

            span.update(output=merged)
            return merged

    def generate_question(self, state: ConversationState, context: list[str], collected_data: dict) -> str:
        state_key = state.value
        missing_items = self.last_missing_requirements or get_state_requirements(state_key)

        prompt = [
            SystemMessage(content=get_state_system_prompt(state_key)),
            HumanMessage(
                content=(
                    f"История диалога:\n{'\n'.join(context[-5:])}\n\n"
                    f"Уже собрано: {', '.join(f'{k}: {v}' for k, v in collected_data.items()) or '-'}\n\n"
                    f"Сгенерируй один персонализированный вопрос, который поможет уточнить: "
                    f"{', '.join(missing_items)}. "
                    "Вопрос должен заканчиваться знаком вопроса."
                )
            ),
        ]
        with observe_span(
            "fsm-generate-question",
            as_type="chain",
            input={"state": state_key, "missing": missing_items},
        ) as span:
            try:
                response = self.llm.invoke(prompt, config=build_langchain_config())
            except ResourceExhausted as exc:
                logging.warning("Gemini quota exceeded in generate_question; falling back to default question")
                span.update(level="ERROR", status_message=str(exc)[:300])
                return "Ошибка апи ключа"
            except Exception as e:
                logging.exception("LLM error in generate_question: %s", e)
                span.update(level="ERROR", status_message=str(e)[:300])
                return "ллм не может сгенерировать вопрос"

            content = response.content.strip()
            if not content:
                fallback = "Не могли бы уточнить ваши цели?"
                span.update(output=fallback)
                return fallback

            if content[-1] not in "?？":
                content = content.rstrip(" .!…") + "?"
            span.update(output=content)
            return content

    def is_state_complete(self, state: ConversationState, context: list[str]) -> bool:
        state_key = state.value
        requirements_list = get_state_requirements(state_key)
        requirements = ", ".join(requirements_list)
        cot_prompt = [
            SystemMessage(content=build_state_completion_system_prompt(state_key, requirements)),
            HumanMessage(content=f"Полный контекст диалога:\n{' '.join(context)}"),
        ]
        with observe_span(
            "fsm-check-state-complete",
            as_type="chain",
            input={"state": state_key, "requirements": requirements_list},
        ) as span:
            try:
                resp = self.llm.invoke(cot_prompt, config=build_langchain_config())
                complete, missing, followup = self._parse_cot_verdict(resp.content)
                self.last_missing_requirements = missing
                self.last_followup_question = followup
                span.update(output={"complete": complete, "missing": missing})
                return complete
            except ResourceExhausted as exc:
                logging.warning("Gemini quota exceeded in is_state_complete; assuming state incomplete")
                span.update(level="ERROR", status_message=str(exc)[:300])
                return False
            except Exception as e:
                logging.exception("LLM error in is_state_complete (CoT): %s", e)
                span.update(level="ERROR", status_message=str(e)[:300])
                return False

    def _parse_cot_verdict(self, text: str) -> tuple[bool, list[str], str | None]:
        verdict_match = re.search(r"VERDICT:\s*(COMPLETE|INCOMPLETE)", text, re.I)
        missing_match = re.search(r"MISSING:\s*(.+)", text, re.I)
        question_match = re.search(r"NEXT_QUESTION:\s*(.+)", text, re.I)

        is_complete = bool(verdict_match and verdict_match.group(1).lower() == "complete")
        missing: list[str] = []
        if missing_match:
            raw = missing_match.group(1).strip()
            if raw and raw.lower() not in {"-", "none"}:
                missing = [s.strip() for s in re.split(r"[;,]", raw) if s.strip()]
        followup = None
        if question_match:
            followup_raw = question_match.group(1).strip()
            if followup_raw:
                followup = followup_raw
        return is_complete, missing, followup

    def validate_user_data(self, collected_data: dict) -> tuple[bool, list[str]]:
        if not collected_data:
            return True, []

        validation_prompt = [
            SystemMessage(content=build_validation_system_prompt()),
            HumanMessage(
                content=(
                    f"Данные пользователя:\n"
                    f"Цели: {collected_data.get('goals', [])}\n"
                    f"Тренировок в неделю: {collected_data.get('workouts_per_microcycle', 'не указано')}\n"
                    f"Оборудование: {collected_data.get('available_equipment', [])}\n"
                    f"Ограничения: {collected_data.get('limits', {})}\n"
                    f"Текущие показатели: {collected_data.get('current_metrics', {})}\n"
                    f"Целевые показатели: {collected_data.get('target_metrics', {})}\n"
                    f"Заметки: {collected_data.get('notes', '-')}"
                )
            ),
        ]

        with observe_span(
            "fsm-validate-user-data",
            as_type="guardrail",
            input={"goals": collected_data.get("goals", []), "notes": collected_data.get("notes")},
        ) as span:
            try:
                resp = self.llm.invoke(validation_prompt, config=build_langchain_config())
                is_valid, warnings = self._parse_validation_result(resp.content)
                span.update(output={"valid": is_valid, "warnings": warnings})
                return is_valid, warnings
            except ResourceExhausted as exc:
                logging.warning("Gemini quota exceeded in validate_user_data; skipping validation")
                span.update(level="ERROR", status_message=str(exc)[:300])
                return True, []
            except Exception as e:
                logging.exception("LLM error in validate_user_data: %s", e)
                span.update(level="ERROR", status_message=str(e)[:300])
                return True, []

    def _parse_validation_result(self, text: str) -> tuple[bool, list[str]]:
        valid_match = re.search(r"VALID:\s*(YES|NO)", text, re.I)
        warnings_match = re.search(r"WARNINGS:\s*(.+?)(?=\nSEVERITY:|$)", text, re.I | re.DOTALL)
        severity_match = re.search(r"SEVERITY:\s*(LOW|MEDIUM|HIGH)", text, re.I)

        is_valid = not (valid_match and valid_match.group(1).upper() == "NO")
        warnings: list[str] = []

        if warnings_match:
            raw = warnings_match.group(1).strip()
            if raw and raw.lower() not in {"-", "none"}:
                warnings = [w.strip() for w in re.split(r"[;\n]", raw) if w.strip() and w.strip() not in {"-", "none"}]

        if severity_match and severity_match.group(1).upper() == "HIGH" and warnings:
            warnings = [f"⚠️ ВАЖНО: {w}" for w in warnings]

        return is_valid, warnings


class ConversationGraph:
    STATE_FLOW = [
        ConversationState.COLLECT_GOALS,
        ConversationState.COLLECT_CONSTRAINTS,
        ConversationState.COLLECT_PREFERENCES,
        ConversationState.GENERATE,
    ]

    def _add_user_message(self, text: str) -> None:
        if not text:
            return
        self.context.append({"role": "user", "content": text})

    def _add_assistant_message(self, text: str) -> None:
        if not text:
            return
        self.context.append({"role": "assistant", "content": text})

    def _build_extractor_input(self, user_input: str) -> str:
        last_assistant = ""
        for turn in reversed(self.context):
            if turn.get("role") == "assistant":
                last_assistant = str(turn.get("content", ""))
                break
        parts: list[str] = []
        if last_assistant:
            parts.append(f"Assistant: {last_assistant}")
        parts.append(f"User: {user_input}")
        return "\n".join(parts)

    def _build_dialog_context(self, max_turns: int = 40) -> list[str]:
        selected = list(self.context)[-max_turns:]
        lines: list[str] = []
        for turn in selected:
            role = turn.get("role")
            content = str(turn.get("content", ""))
            if not content:
                continue
            if role == "user":
                prefix = "Пользователь"
            elif role == "assistant":
                prefix = "Ассистент"
            else:
                prefix = "Сообщение"
            lines.append(f"{prefix}: {content}")
        return lines

    async def _build_user_input(self) -> UserDataInput:
        goals = self.collected_data.get("goals")

        workouts_per_microcycle = self.collected_data.get("workouts_per_microcycle")
        microcycles_per_mesocycle = self.collected_data.get("microcycles_per_mesocycle")
        mesocycles_per_plan = self.collected_data.get("mesocycles_per_plan")

        equipment = self.collected_data.get("available_equipment")
        if not isinstance(equipment, list) or not equipment:
            equipment = ["barbell", "dumbbells", "machine", "cable", "bodyweight"]

        return UserDataInput(
            goals=goals,
            available_equipment=equipment,
            workouts_per_microcycle=workouts_per_microcycle,
            microcycles_per_mesocycle=microcycles_per_mesocycle,
            mesocycles_per_plan=mesocycles_per_plan,
            plan_duration_weeks=self.collected_data.get("plan_duration_weeks"),
            limits=self.collected_data.get("limits"),
            notes=self.collected_data.get("notes"),
            current_metrics=self.collected_data.get("current_metrics"),
            target_metrics=self.collected_data.get("target_metrics"),
            normalization_unit=self.collected_data.get("normalization_unit"),
            normalization_value=self.collected_data.get("normalization_value"),
        )

    async def _save_plan(self, plan: TrainingPlan) -> str:
        if not self.user_id:
            temp_id = f"TEMP_PLAN_{int(time.time())}"
            logging.warning("No user_id available; returning temporary plan ID %s", temp_id)
            return temp_id

        try:
            response = await save_plan_to_plans_service(plan, self.user_id)
            if isinstance(response, dict) and response.get("id"):
                plan_id = str(response["id"])
                logging.info("Successfully saved plan to plans-service with ID: %s", plan_id)
                return plan_id
            temp_id = f"TEMP_PLAN_{int(time.time())}"
            logging.error("Unexpected response from plans-service; using temporary ID %s", temp_id)
            return temp_id
        except Exception as e:
            logging.error("Failed to save plan via plans-service: %s", e)
            return f"TEMP_PLAN_{int(time.time())}"

    async def process_response(self, user_input: str) -> tuple[str, bool]:
        initial_state = self.current_state()
        with observe_span(
            "fsm-plan-turn",
            as_type="agent",
            input={"user_input": user_input},
            metadata={"fsm_state": initial_state.value},
        ) as span:
            reply, done = await self._process_response_inner(user_input)
            span.update(output={"reply": reply, "done": done, "next_state": self.current_state().value})
            return reply, done

    async def _process_response_inner(self, user_input: str) -> tuple[str, bool]:
        self._add_user_message(user_input)

        extractor_input = self._build_extractor_input(user_input)
        extracted = self.autonomy.extract_user_data(extractor_input)
        if extracted:
            self.collected_data.update(extracted)

        current_state = self.current_state()

        if current_state == ConversationState.GENERATE:
            is_valid, warnings = self.autonomy.validate_user_data(self.collected_data)

            confirm_tokens = {"continue", "продолжить", "ok", "ок", "go", "generate"}
            user_tok = user_input.lower().strip()

            if warnings and user_tok not in confirm_tokens:
                self.autonomy.validation_warnings = warnings
                warnings_text = "\n• " + "\n• ".join(warnings)
                message = (
                    f"Обнаружены следующие моменты, требующие внимания:{warnings_text}\n\n"
                    f"Хотите продолжить генерацию плана или внести изменения? "
                    f"Напишите 'continue' для генерации или опишите, что хотите изменить."
                )
                self._add_assistant_message(message)
                return message, False

            self.autonomy.validation_warnings = []

            user_data = await self._build_user_input()
            try:
                plan, plan_summary = await generate_training_plan_with_summary(user_data)
            except ResourceExhausted:
                logging.warning("Gemini quota exceeded during plan generation; please try later")
                message = "Извините, лимит генерации плана исчерпан. Пожалуйста, попробуйте позже."
                self._add_assistant_message(message)
                return message, True
            except Exception as e:
                logging.exception("Plan generation failed: %s", e)
                message = "Произошла ошибка при генерации плана. Попробуйте позже."
                self._add_assistant_message(message)
                return message, True
            plan_id = await self._save_plan(plan)

            summary_text = (plan_summary or "").strip() if "plan_summary" in locals() else ""
            if summary_text:
                message = f"Ваш план тренировок готов! ID: {plan_id}\n\n" f"Краткое саммари плана:\n{summary_text}"
            else:
                message = f"Ваш план тренировок готов! ID: {plan_id}"
            self._add_assistant_message(message)
            return message, True

        dialog_context = self._build_dialog_context()
        is_complete = self.autonomy.is_state_complete(current_state, dialog_context)
        self.state_completed[current_state] = is_complete

        if is_complete:
            if not self.next_state():
                self.state_index = len(self.STATE_FLOW) - 1
        else:
            for idx, st in enumerate(self.STATE_FLOW):
                if not self.state_completed[st]:
                    self.state_index = idx
                    break

        current_state = self.current_state()
        if current_state == ConversationState.GENERATE:
            message = "Вся информация собрана! Проверяю корректность данных..."
            self._add_assistant_message(message)
            return message, False

        followup = self.autonomy.last_followup_question
        if followup:
            self._add_assistant_message(followup)
            return followup, False
        question = self.autonomy.generate_question(current_state, dialog_context, self.collected_data)
        self._add_assistant_message(question)
        return question, False

    def current_state(self) -> ConversationState:
        return self.STATE_FLOW[self.state_index]

    def __init__(self, user_id: str | None = None):
        self.state_index = 0
        self.context: deque[dict[str, Any]] = deque(maxlen=60)
        self.autonomy = AutonomyManager()
        self.collected_data = {}

        self.state_completed: dict[ConversationState, bool] = {s: False for s in self.STATE_FLOW}
        self.user_id: str | None = user_id

    def next_state(self):
        for idx in range(self.state_index + 1, len(self.STATE_FLOW)):
            if not self.state_completed[self.STATE_FLOW[idx]]:
                self.state_index = idx
                return True
        return False

    def to_state(self) -> dict[str, Any]:
        return {
            "state_index": self.state_index,
            "state_completed": {state.value: self.state_completed.get(state, False) for state in self.STATE_FLOW},
            "context": list(self.context),
            "collected_data": dict(self.collected_data),
            "user_id": self.user_id,
            "autonomy": {
                "last_missing_requirements": list(self.autonomy.last_missing_requirements),
                "last_followup_question": self.autonomy.last_followup_question,
                "validation_warnings": list(self.autonomy.validation_warnings),
            },
        }

    @classmethod
    def from_state(
        cls,
        state: dict[str, Any] | None = None,
        user_id: str | None = None,
    ) -> "ConversationGraph":
        resolved_user_id = user_id or (state or {}).get("user_id")
        graph = cls(user_id=resolved_user_id)

        if not state:
            return graph

        state_index = state.get("state_index")
        if isinstance(state_index, int) and 0 <= state_index < len(graph.STATE_FLOW):
            graph.state_index = state_index

        stored_completed = state.get("state_completed")
        if isinstance(stored_completed, dict):
            for conv_state in graph.STATE_FLOW:
                value = stored_completed.get(conv_state.value)
                if isinstance(value, bool):
                    graph.state_completed[conv_state] = value

        context_entries = state.get("context")
        if isinstance(context_entries, list):
            graph.context.clear()
            for entry in context_entries[-graph.context.maxlen :]:
                if isinstance(entry, dict):
                    role = entry.get("role")
                    content = entry.get("content")
                    graph.context.append(
                        {
                            "role": role if isinstance(role, str) else str(role),
                            "content": content if isinstance(content, str) else str(content),
                        }
                    )

        collected_data = state.get("collected_data")
        if isinstance(collected_data, dict):
            graph.collected_data = dict(collected_data)

        autonomy_state = state.get("autonomy")
        if isinstance(autonomy_state, dict):
            lmr = autonomy_state.get("last_missing_requirements")
            if isinstance(lmr, list):
                graph.autonomy.last_missing_requirements = [str(item) for item in lmr]

            followup = autonomy_state.get("last_followup_question")
            if followup is None or isinstance(followup, str):
                graph.autonomy.last_followup_question = followup

            warnings = autonomy_state.get("validation_warnings")
            if isinstance(warnings, list):
                graph.autonomy.validation_warnings = [str(item) for item in warnings]

        return graph


async def fsm_plan_generator(
    user_input: str,
    state: dict[str, Any] | None = None,
    *,
    user_id: str | None = None,
) -> tuple[str, bool, dict[str, Any]]:
    graph = ConversationGraph.from_state(state, user_id=user_id)
    reply, done = await graph.process_response(user_input)
    return reply, done, graph.to_state()
