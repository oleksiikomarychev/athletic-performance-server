import json

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, Message
from bot.services.account_link import resolve_user_id
from bot.services.api_client import (
    WorkoutApiError,
    WorkoutApiUnavailableError,
    get_api_client,
)

router = Router(name="export")

API_UNAVAILABLE_TEXT = (
    "⚠️ Сервер WorkoutApp тимчасово недоступний. " "Неможливо виконати експорт даних зараз — спробуйте пізніше."
)


@router.message(Command("export"))
async def command_export_handler(message: Message) -> None:
    user_id = resolve_user_id(message.from_user.id)
    api = get_api_client()

    try:
        snapshot = await api.export_user_snapshot(user_id)
    except WorkoutApiUnavailableError:
        await message.answer(API_UNAVAILABLE_TEXT)
        return
    except WorkoutApiError as exc:
        await message.answer(f"❌ Не вдалося експортувати дані: {exc.detail or exc}")
        return

    payload = json.dumps(snapshot, ensure_ascii=False, indent=2).encode("utf-8")
    doc = BufferedInputFile(payload, filename="workout_data.json")
    await message.answer_document(
        document=doc,
        caption="Ось ваш актуальний експорт даних з WorkoutApp.",
    )
