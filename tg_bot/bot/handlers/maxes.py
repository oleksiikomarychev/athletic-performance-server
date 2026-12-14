from aiogram import F, Router, html
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from bot.services.account_link import resolve_user_id
from bot.services.api_client import (
    WorkoutApiError,
    WorkoutApiUnavailableError,
    get_api_client,
)

router = Router(name="maxes")

API_UNAVAILABLE_TEXT = "⚠️ Сервер WorkoutApp тимчасово недоступний. " "Спробуйте повторити запит пізніше."


class AddMaxState(StatesGroup):
    waiting_for_weight = State()


COMMON_EXERCISES = [
    {"id": 35, "name_ua": "Присідання", "name_en": "Barbell Back Squat"},
    {"id": 15, "name_ua": "Жим лежачи", "name_en": "Barbell Bench Press"},
    {"id": 29, "name_ua": "Станова тяга", "name_en": "Deadlift"},
    {"id": 19, "name_ua": "Армійський жим", "name_en": "Overhead Press"},
    {"id": 24, "name_ua": "Підтягування", "name_en": "Pull-Up"},
    {"id": 49, "name_ua": "Бруси (Chest Dip)", "name_en": "Chest Dip"},
]

COMMON_EXERCISES_BY_ID = {ex["id"]: ex for ex in COMMON_EXERCISES}


@router.message(Command("maxes"))
async def command_maxes_handler(message: Message) -> None:
    user_id = resolve_user_id(message.from_user.id)
    api = get_api_client()

    try:
        maxes = await api.get_user_maxes(user_id)
    except WorkoutApiUnavailableError:
        await message.answer(API_UNAVAILABLE_TEXT)
        return
    except WorkoutApiError as exc:
        await message.answer(f"❌ Не вдалося отримати максимуми: {exc.detail or exc}")
        return

    if not maxes:
        text = "У вас ще немає доданих максимумів.\n"
    else:
        lines = ["Ваші поточні максимуми:"]
        for m in maxes:
            ex_id = m.get("exercise_id")
            ex_info = COMMON_EXERCISES_BY_ID.get(ex_id)
            name = ex_info["name_ua"] if ex_info else (m.get("exercise_name") or f"Вправа {ex_id}")
            max_weight = m.get("max_weight", "?")
            rep_max = m.get("rep_max", 1)
            true_1rm = m.get("true_1rm") or m.get("verified_1rm") or "?"
            lines.append(f"• {html.bold(str(name))}: {max_weight} кг x {rep_max} (1RM: {true_1rm} кг)")
        text = "\n".join(lines) + "\n\n"

    text += "Щоб додати новий максимум, введіть команду /add_max"
    await message.answer(text)


@router.message(Command("add_max"))
async def command_add_max(message: Message, state: FSMContext) -> None:
    builder = InlineKeyboardBuilder()
    for ex in COMMON_EXERCISES:
        builder.button(text=ex["name_ua"], callback_data=f"max_ex:{ex['id']}")
    builder.adjust(2)

    await message.answer("Оберіть вправу:", reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith("max_ex:"))
async def process_exercise_selection(callback: CallbackQuery, state: FSMContext) -> None:
    ex_id = int(callback.data.split(":", 1)[1])
    ex_info = COMMON_EXERCISES_BY_ID.get(ex_id)

    if not ex_info:
        await callback.answer("Вправа не знайдена.", show_alert=True)
        return

    await state.update_data(
        exercise_id=ex_id,
        exercise_name=ex_info["name_en"],
        exercise_ua=ex_info["name_ua"],
    )

    await callback.message.edit_text(
        f"Ви обрали: {html.bold(ex_info['name_ua'])}\n"
        "Введіть ваш піднятий 1ПМ (максимальна вага на 1 повторення у кг):"
    )
    await state.set_state(AddMaxState.waiting_for_weight)
    await callback.answer()


@router.message(AddMaxState.waiting_for_weight)
async def process_weight(message: Message, state: FSMContext) -> None:
    try:
        weight = float((message.text or "").strip().replace(",", "."))
    except ValueError:
        await message.answer("Будь ласка, введіть числове значення (наприклад: 100 або 100.5).")
        return

    if weight <= 0:
        await message.answer("Вага має бути більшою за 0.")
        return

    data = await state.get_data()
    user_id = resolve_user_id(message.from_user.id)
    ex_id = data["exercise_id"]
    ex_ua = data.get("exercise_ua") or data.get("exercise_name") or f"Вправа {ex_id}"

    api = get_api_client()
    try:
        saved = await api.create_user_max(
            user_id,
            exercise_id=ex_id,
            max_weight=weight,
            rep_max=1,
            true_1rm=weight,
        )
    except WorkoutApiUnavailableError:
        await message.answer(API_UNAVAILABLE_TEXT)
        return
    except WorkoutApiError as exc:
        await message.answer(f"❌ Не вдалося зберегти максимум: {exc.detail or exc}")
        return

    await state.clear()
    saved_1rm = saved.get("true_1rm") or saved.get("max_weight") or weight
    await message.answer(
        "Максимум успішно додано!\n"
        f"Вправа: {html.bold(str(ex_ua))}\n"
        f"Ваш новий 1RM: {html.bold(f'{saved_1rm} кг')}"
    )


@router.message(Command("multi_maxes"))
async def command_multi_maxes(message: Message) -> None:
    # Format: /multi_maxes Присідання: 100, Жим лежачи: 80
    user_id = resolve_user_id(message.from_user.id)

    text = (message.text or "").replace("/multi_maxes", "", 1).strip()
    if not text:
        await message.answer("Формат: /multi_maxes Присідання: 100, Жим лежачи: 80")
        return

    name_to_id: dict[str, int] = {}
    for ce in COMMON_EXERCISES:
        name_to_id[ce["name_ua"].lower().strip()] = ce["id"]
        name_to_id[ce["name_en"].lower().strip()] = ce["id"]

    api = get_api_client()
    added_names: list[str] = []

    for part in text.split(","):
        if ":" not in part:
            continue
        name_part, weight_part = part.split(":", 1)
        name_part = name_part.strip()
        weight_part = weight_part.strip()

        try:
            weight = float(weight_part.replace(",", "."))
        except ValueError:
            continue
        if weight <= 0:
            continue

        ex_id = name_to_id.get(name_part.lower())
        if ex_id is None and name_part.isdigit():
            ex_id = int(name_part)
        if ex_id is None:
            continue

        try:
            await api.create_user_max(
                user_id,
                exercise_id=ex_id,
                max_weight=weight,
                rep_max=1,
                true_1rm=weight,
            )
        except WorkoutApiUnavailableError:
            await message.answer(API_UNAVAILABLE_TEXT)
            return
        except WorkoutApiError as exc:
            await message.answer(f"❌ Не вдалося зберегти максимум для {html.bold(name_part)}: {exc.detail or exc}")
            return

        added_names.append(f"{name_part}: {weight} кг")

    if added_names:
        await message.answer(
            "✅ Максимуми успішно оновлено:\n"
            + "\n".join(added_names)
            + "\n\nТепер ви можете перейти до /plans та застосувати план!"
        )
    else:
        await message.answer(
            "❌ Не вдалося розпізнати жодної ваги або вправи. " "Перевірте формат: Присідання: 100, Жим лежачи: 80"
        )
