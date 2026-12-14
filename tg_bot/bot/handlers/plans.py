from aiogram import F, Router, html
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from bot.services.account_link import resolve_user_id
from bot.services.api_client import (
    WorkoutApiError,
    WorkoutApiUnavailableError,
    get_api_client,
)

router = Router(name="plans")

API_UNAVAILABLE_TEXT = "⚠️ Сервер WorkoutApp тимчасово недоступний. " "Спробуйте повторити запит пізніше."


def _format_date(value: object) -> str:
    if not value:
        return "—"
    raw = str(value)
    return raw.split("T", 1)[0]


@router.message(Command("plans"))
async def command_plans_handler(message: Message) -> None:
    user_id = resolve_user_id(message.from_user.id)
    api = get_api_client()

    try:
        active_plan = await api.get_active_applied_plan(user_id)
    except WorkoutApiUnavailableError:
        await message.answer(API_UNAVAILABLE_TEXT)
        return
    except WorkoutApiError as exc:
        await message.answer(f"❌ Не вдалося перевірити активний план: {exc.detail or exc}")
        return

    if active_plan:
        calendar_plan = active_plan.get("calendar_plan") or {}
        plan_name = (
            calendar_plan.get("name")
            or active_plan.get("name")
            or f"План #{active_plan.get('calendar_plan_id', active_plan.get('id'))}"
        )
        builder = InlineKeyboardBuilder()
        builder.button(
            text="❌ Відмовитись від плану",
            callback_data=f"drop_plan:{active_plan['id']}",
        )

        await message.answer(
            f"💪 Ваш поточний активний план: {html.bold(str(plan_name))}\n"
            f"📅 Дата початку: {_format_date(active_plan.get('start_date'))}\n"
            f"🏁 Дата завершення: {_format_date(active_plan.get('end_date'))}\n\n"
            "Щоб переглянути деталі або почати тренування, скористайтеся /workout",
            reply_markup=builder.as_markup(),
        )
        return

    try:
        plans = await api.list_calendar_plans(user_id)
    except WorkoutApiUnavailableError:
        await message.answer(API_UNAVAILABLE_TEXT)
        return
    except WorkoutApiError as exc:
        await message.answer(f"❌ Не вдалося завантажити список планів: {exc.detail or exc}")
        return

    if not plans:
        await message.answer("На жаль, наразі немає доступних планів.")
        return

    keyboard_rows: list[list[InlineKeyboardButton]] = []
    text = "У вас немає активного плану. Доступні плани:\n\n"

    for plan in plans:
        plan_id = plan.get("id")
        name = str(plan.get("name") or f"План #{plan_id}")
        duration = plan.get("duration_weeks")
        duration_label = f" ({duration} тижнів)" if duration is not None else ""
        desc = plan.get("description") or plan.get("primary_goal") or "Без опису"
        text += f"• {html.bold(name)}{duration_label}\n  {desc}\n\n"
        if plan_id is not None:
            keyboard_rows.append(
                [
                    InlineKeyboardButton(
                        text=f"Застосувати: {name}",
                        callback_data=f"apply_plan_{plan_id}",
                    )
                ]
            )

    reply_markup = InlineKeyboardMarkup(inline_keyboard=keyboard_rows)
    await message.answer(text, reply_markup=reply_markup)


@router.callback_query(F.data.startswith("apply_plan_"))
async def callback_apply_plan(callback: CallbackQuery) -> None:
    plan_id = int(callback.data.rsplit("_", 1)[-1])
    user_id = resolve_user_id(callback.from_user.id)
    api = get_api_client()

    try:
        maxes = await api.get_user_maxes(user_id)
    except WorkoutApiUnavailableError:
        await callback.message.edit_text(API_UNAVAILABLE_TEXT)
        await callback.answer()
        return
    except WorkoutApiError as exc:
        await callback.message.edit_text(
            f"❌ Не вдалося отримати максимуми перед застосуванням плану: {exc.detail or exc}"
        )
        await callback.answer()
        return

    latest_by_exercise: dict[int, int] = {}
    fallback_ids: list[int] = []
    for item in maxes:
        max_id = item.get("id")
        if max_id is None:
            continue
        ex_id = item.get("exercise_id")
        if ex_id is not None:
            latest_by_exercise[int(ex_id)] = int(max_id)
        else:
            fallback_ids.append(int(max_id))

    user_max_ids = list(latest_by_exercise.values()) + fallback_ids
    if not user_max_ids:
        await callback.message.edit_text(
            "⚠️ Для застосування плану потрібно спершу додати хоча б один максимум (1ПМ).\n"
            "Скористайтеся /add_max або /multi_maxes."
        )
        await callback.answer()
        return

    try:
        await api.apply_calendar_plan(
            user_id,
            plan_id,
            user_max_ids=user_max_ids,
        )
    except WorkoutApiUnavailableError:
        await callback.message.edit_text(API_UNAVAILABLE_TEXT)
        await callback.answer()
        return
    except WorkoutApiError as exc:
        await callback.message.edit_text(f"❌ Помилка при застосуванні плану: {exc.detail or exc}")
        await callback.answer()
        return

    await callback.message.edit_text(
        "✅ План успішно застосовано!\n\n"
        "Ваги для вправ були розраховані на основі ваших повторних максимумів.\n"
        "Використовуйте /workout щоб розпочати тренування."
    )
    await callback.answer()


@router.callback_query(F.data.startswith("drop_plan:"))
async def callback_drop_plan(callback: CallbackQuery) -> None:
    applied_plan_id = int(callback.data.split(":", 1)[1])
    user_id = resolve_user_id(callback.from_user.id)
    api = get_api_client()

    try:
        await api.cancel_applied_plan(user_id, applied_plan_id)
    except WorkoutApiUnavailableError:
        await callback.message.edit_text(API_UNAVAILABLE_TEXT)
        await callback.answer()
        return
    except WorkoutApiError as exc:
        if exc.status_code == 404:
            await callback.answer(
                "План не знайдено або він вже неактивний.",
                show_alert=True,
            )
            return
        await callback.message.edit_text(f"❌ Не вдалося скасувати план: {exc.detail or exc}")
        await callback.answer()
        return

    await callback.message.edit_text(
        "✅ Ви успішно відмовилися від поточного плану.\n" "Введіть /plans, щоб обрати новий."
    )
    await callback.answer()
