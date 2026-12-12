from typing import Any

from fastapi import WebSocket

from ..observability import record_turn_output
from ..prompts.analytics_summary import (
    build_analyze_coach_athletes_portfolio_prompt,
    build_analyze_completed_workouts_prompt,
    build_analyze_plan_macros_prompt,
    build_analyze_user_max_prompt,
)
from .simple_chat import simple_chat_generator


async def _send_assistant_message(websocket: WebSocket, session_id: str, content: str | None) -> None:
    if content:
        record_turn_output(content)
    await websocket.send_json(
        {
            "type": "message",
            "role": "assistant",
            "content": content,
            "session_id": session_id,
        }
    )


class ToolResultDispatcher:
    async def dispatch(
        self,
        result: Any,
        websocket: WebSocket,
        session_id: str,
        user_id: str,
        chat_state: dict[str, Any] | None,
        content: str,
        active_applied_plan_id: int | None,
    ) -> tuple[dict[str, Any] | None, bool]:
        tool_res = result.tool_result
        tool_name = result.tool_name

        if tool_name == "recommend_calendar_plans":
            if isinstance(tool_res, dict) and tool_res.get("error"):
                await _send_assistant_message(
                    websocket, session_id, f"Не удалось подобрать план: {tool_res.get('error')}"
                )
                return chat_state, True

            matches = []
            if isinstance(tool_res, dict):
                matches = tool_res.get("matches") or []

            if not isinstance(matches, list) or not matches:
                msg = (
                    "В текущем списке не нашёл подходящих планов. "
                    "Попробуй уточнить критерии или ослабить ограничения."
                )
                if isinstance(tool_res, dict) and tool_res.get("message"):
                    msg = str(tool_res.get("message"))
                await _send_assistant_message(websocket, session_id, msg)
                return chat_state, True

            lines: list[str] = ["Подходящие планы из списка на экране:"]
            for i, m in enumerate(matches[:5], start=1):
                if not isinstance(m, dict):
                    continue
                pid = m.get("id")
                name = m.get("name")
                weeks = m.get("duration_weeks")
                freq = m.get("intended_frequency_per_week")
                goal = m.get("primary_goal")
                lvl = m.get("intended_experience_level")
                vol = m.get("volume_inferred")
                reasons = m.get("reasons")
                reasons_str = ""
                if isinstance(reasons, list) and reasons:
                    reasons_str = " | " + "; ".join(str(r) for r in reasons[:3])

                meta_parts = []
                if weeks is not None:
                    meta_parts.append(f"{weeks}w")
                if freq is not None:
                    meta_parts.append(f"{freq}x/week")
                if vol:
                    meta_parts.append(f"vol={vol}")
                if goal:
                    meta_parts.append(f"goal={goal}")
                if lvl:
                    meta_parts.append(f"lvl={lvl}")
                meta = " • ".join(meta_parts)

                header = f"{i}) [{pid}] {name}"
                if meta:
                    header += f" — {meta}"
                lines.append(header + reasons_str)

            lines.append("\nХочешь, чтобы я выбрал 1 лучший вариант или составил shortlist из 2-3?")

            await _send_assistant_message(websocket, session_id, "\n".join(lines))

            return chat_state, True

        if tool_name == "applied_plan_schedule_shift":
            summary = tool_res.get("summary") or {}
            command = tool_res.get("schedule_shift_command") or {}
            mode = tool_res.get("mode") or "apply"

            workouts_shifted = summary.get("workouts_shifted")
            days = summary.get("days")
            msg = "Schedule shift applied."
            if workouts_shifted is not None and days is not None:
                msg = f"Shifted {workouts_shifted} workouts by {days} day(s)."

            await _send_assistant_message(websocket, session_id, msg)

            await websocket.send_json(
                {
                    "type": "mass_edit_result",
                    "session_id": session_id,
                    "variant": "applied_schedule_shift",
                    "mode": mode,
                    "applied_plan_id": active_applied_plan_id,
                    "summary": summary,
                    "schedule_shift_command": command,
                }
            )

            return chat_state, True

        if tool_name == "applied_plan_mass_edit":
            summary = tool_res.get("summary") or {}
            command = tool_res.get("mass_edit_command")
            cmd_mode = None
            if isinstance(command, dict):
                cmd_mode = command.get("mode")

            mode = summary.get("mode") or cmd_mode or "preview"

            w_matched = summary.get("workouts_matched", 0)
            sets_matched = summary.get("sets_matched", 0)
            sets_modified = summary.get("sets_modified", 0)

            if mode == "apply":
                msg = f"Plan updated: {w_matched} workouts matched, {sets_modified} sets modified."
            else:
                msg = (
                    "Preview of changes: "
                    f"{w_matched} workouts would be affected, "
                    f"{sets_matched} sets would be updated if you apply these changes."
                )

            await _send_assistant_message(websocket, session_id, msg)

            await websocket.send_json(
                {
                    "type": "mass_edit_result",
                    "session_id": session_id,
                    "variant": "applied_plan",
                    "mode": mode,
                    "applied_plan_id": active_applied_plan_id,
                    "summary": summary,
                    "mass_edit_command": command,
                    "instructions": tool_res.get("instructions"),
                }
            )

            return chat_state, True

        if tool_name == "analyze_plan_progress":
            error_msg = tool_res.get("error")
            if error_msg:
                msg = f"Не удалось проанализировать план: {error_msg}"
                await _send_assistant_message(websocket, session_id, msg)
            else:
                summary_text = tool_res.get("summary", "")
                recs = tool_res.get("recommendations", [])

                msg_parts = []
                if summary_text:
                    msg_parts.append(summary_text)
                if recs:
                    msg_parts.append("\n**Recommendations:**")
                    for r in recs:
                        msg_parts.append(f"- {r}")
                if not msg_parts:
                    msg_parts.append(
                        "План проанализирован, но нет данных для подробного текста. "
                        "Попробуй переформулировать запрос или уточнить, что именно нужно."
                    )

                await _send_assistant_message(websocket, session_id, "\n".join(msg_parts))

            return chat_state, True

        if tool_name == "analyze_plan_macros":
            prompt_context = build_analyze_plan_macros_prompt(tool_res, content)

            chat_res = await simple_chat_generator(
                prompt_context,
                state=chat_state,
                user_id=user_id,
            )
            chat_state = chat_res.get("state")
            reply = chat_res.get("reply")

            await _send_assistant_message(websocket, session_id, reply)

            return chat_state, True

        if tool_name == "create_manage_macros":
            if tool_res.get("error"):
                msg = f"Failed to create macro: {tool_res['error']}"
            else:
                m_name = tool_res.get("details", {}).get("name", "Macro")
                msg = f"✅ Successfully created macro: **{m_name}**. It is now active for your plan."

            await _send_assistant_message(websocket, session_id, msg)

            return chat_state, True

        if tool_name == "analyze_user_max_data":
            prompt_context = build_analyze_user_max_prompt(tool_res, content)

            chat_res = await simple_chat_generator(
                prompt_context,
                state=chat_state,
                user_id=user_id,
            )
            chat_state = chat_res.get("state")
            reply = chat_res.get("reply")

            await _send_assistant_message(websocket, session_id, reply)

            return chat_state, True

        if tool_name == "analyze_completed_workouts":
            prompt_context = build_analyze_completed_workouts_prompt(tool_res, content)

            chat_res = await simple_chat_generator(
                prompt_context,
                state=chat_state,
                user_id=user_id,
            )
            chat_state = chat_res.get("state")
            reply = chat_res.get("reply")

            await _send_assistant_message(websocket, session_id, reply)

            return chat_state, True

        if tool_name == "analyze_coach_athletes_portfolio":
            prompt_context = build_analyze_coach_athletes_portfolio_prompt(tool_res, content)

            chat_res = await simple_chat_generator(
                prompt_context,
                state=chat_state,
                user_id=user_id,
            )
            chat_state = chat_res.get("state")
            reply = chat_res.get("reply")

            await _send_assistant_message(websocket, session_id, reply)

            return chat_state, True

        await _send_assistant_message(websocket, session_id, "Action completed.")

        return chat_state, True
