from aiogram import F, Router, html
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from bot.handlers.maxes import COMMON_EXERCISES_BY_ID
from bot.services.account_link import resolve_user_id
from bot.services.api_client import (
    WorkoutApiError,
    WorkoutApiUnavailableError,
    get_api_client,
)

router = Router(name="workout")

API_UNAVAILABLE_TEXT = "⚠️ Сервер WorkoutApp тимчасово недоступний. " "Спробуйте повторити запит пізніше."


def _resolve_exercise_name(exercise: dict) -> str:
    if exercise.get("exercise_name"):
        return str(exercise["exercise_name"])
    definition = exercise.get("exercise_definition") or {}
    if isinstance(definition, dict) and definition.get("name"):
        return str(definition["name"])
    ex_id = exercise.get("exercise_list_id") or exercise.get("exercise_id")
    if ex_id in COMMON_EXERCISES_BY_ID:
        return COMMON_EXERCISES_BY_ID[ex_id]["name_ua"]
    return f"Вправа {ex_id}" if ex_id is not None else "Вправа"


@router.message(Command("workout"))
async def command_workout_handler(message: Message, state: FSMContext | None = None) -> None:
    user_id = resolve_user_id(message.from_user.id)
    api = get_api_client()

    try:
        workout = await api.get_next_workout(user_id)
    except WorkoutApiUnavailableError:
        await message.answer(API_UNAVAILABLE_TEXT)
        return
    except WorkoutApiError as exc:
        await message.answer(f"❌ Не вдалося завантажити тренування: {exc.detail or exc}")
        return

    if not workout:
        await message.answer("Не знайдено запланованих тренувань. Перевірте активний план у /plans.")
        return

    exercises = workout.get("exercise_instances") or workout.get("exercises") or []
    workout_name = workout.get("name") or f"Тренування #{workout.get('id')}"

    text_lines = [f"🏋️‍♂️ {html.bold('Ваше тренування:')} {workout_name}\n"]

    if not exercises:
        text_lines.append("Список вправ порожній.\n")
    else:
        for idx, ex in enumerate(exercises):
            ex_name = _resolve_exercise_name(ex)
            text_lines.append(f"{idx + 1}. {html.bold(ex_name)}")

            sets = ex.get("sets") or []
            for s_idx, s in enumerate(sets):
                weight = s.get("working_weight") if s.get("working_weight") is not None else s.get("weight")
                reps = s.get("volume") if s.get("volume") is not None else s.get("reps")
                effort = s.get("effort") if s.get("effort") is not None else s.get("rpe")

                target_weight = f"{weight} кг" if weight is not None else "вага не розрахована"
                vol_text = f"{reps} повт." if reps is not None else "Макс. повт. (AMRAP)"
                rpe_text = f" @ RPE {effort}" if effort is not None else ""
                text_lines.append(f"   Підхід {s_idx + 1}: {vol_text}{rpe_text} -> {html.bold(target_weight)}")

            text_lines.append("")

    builder = InlineKeyboardBuilder()
    status = str(workout.get("status") or "").lower()
    workout_id = workout["id"]
    if status not in {"in_progress", "started"}:
        builder.button(
            text="▶️ Почати тренування",
            callback_data=f"start_workout:{workout_id}",
        )
    builder.button(
        text="✅ Завершити тренування",
        callback_data=f"finish_workout:{workout_id}",
    )
    builder.adjust(1)

    await message.answer("\n".join(text_lines), reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith("start_workout:"))
async def start_workout_callback(callback: CallbackQuery, state: FSMContext | None = None) -> None:
    workout_id = int(callback.data.split(":", 1)[1])
    user_id = resolve_user_id(callback.from_user.id)
    api = get_api_client()

    try:
        await api.start_workout(user_id, workout_id)
    except WorkoutApiUnavailableError:
        await callback.message.answer(API_UNAVAILABLE_TEXT)
        await callback.answer()
        return
    except WorkoutApiError as exc:
        if exc.status_code == 404:
            await callback.answer("Тренування не знайдено.", show_alert=True)
            return
        await callback.message.answer(f"❌ Не вдалося почати тренування: {exc.detail or exc}")
        await callback.answer()
        return

    builder = InlineKeyboardBuilder()
    builder.button(
        text="✅ Завершити тренування",
        callback_data=f"finish_workout:{workout_id}",
    )
    base_text = callback.message.html_text or callback.message.text or ""
    await callback.message.edit_text(
        base_text + "\n\n▶️ Тренування розпочато!",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("finish_workout:"))
async def finish_workout_callback(callback: CallbackQuery, state: FSMContext | None = None) -> None:
    workout_id = int(callback.data.split(":", 1)[1])
    user_id = resolve_user_id(callback.from_user.id)
    api = get_api_client()

    try:
        await api.finish_workout(user_id, workout_id)
    except WorkoutApiUnavailableError:
        await callback.message.answer(API_UNAVAILABLE_TEXT)
        await callback.answer()
        return
    except WorkoutApiError as exc:
        if exc.status_code == 404:
            await callback.answer(
                "Тренування вже завершено або не знайдено.",
                show_alert=True,
            )
            return
        await callback.message.answer(f"❌ Не вдалося завершити тренування: {exc.detail or exc}")
        await callback.answer()
        return

    base_text = callback.message.html_text or callback.message.text or ""
    await callback.message.edit_text(
        base_text + "\n\n🎉 Тренування завершено та збережено!",
        reply_markup=None,
    )
    await callback.answer()
