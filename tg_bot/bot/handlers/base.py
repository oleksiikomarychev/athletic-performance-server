from aiogram import Router, html
from aiogram.filters import Command, CommandStart
from aiogram.types import Message
from bot.services.account_link import link_user, resolve_user_id, unlink_user

router = Router(name="base")


@router.message(CommandStart())
async def command_start_handler(message: Message) -> None:
    user_id = resolve_user_id(message.from_user.id)
    text = (
        f"Привіт, {html.bold(message.from_user.full_name)}!\n\n"
        "Я WorkoutApp Telegram Bot. Мої можливості:\n"
        "🔗 /link &lt;uid&gt; - Прив'язати основний акаунт WorkoutApp\n"
        "💪 /maxes - Ваші повторні максимуми\n"
        "📅 /plans - Плани тренувань\n"
        "🏋️ /workout - Почати тренування\n"
        "💾 /export - Експортувати дані\n\n"
        f"Поточний ID акаунта: {html.code(user_id)}"
    )
    await message.answer(text)


@router.message(Command("link"))
async def command_link_handler(message: Message) -> None:
    raw_text = (message.text or "").strip()
    parts = raw_text.split(maxsplit=1)

    if len(parts) < 2 or not parts[1].strip():
        current_uid = resolve_user_id(message.from_user.id)
        await message.answer(
            "Використання: /link &lt;ваш_uid&gt;\n"
            "Щоб скинути прив'язку: /link unlink\n"
            f"Поточний ID акаунта: {html.code(current_uid)}"
        )
        return

    arg = parts[1].strip()
    if arg.lower() in {"unlink", "reset"}:
        unlink_user(message.from_user.id)
        current_uid = resolve_user_id(message.from_user.id)
        await message.answer("🔄 Прив'язку скинуто.\n" f"Поточний ID акаунта: {html.code(current_uid)}")
        return

    try:
        linked_uid = link_user(message.from_user.id, arg)
    except ValueError:
        await message.answer("❌ Некоректний UID. Вкажіть ідентифікатор без пробілів, наприклад:\n" "/link user_abc123")
        return

    await message.answer(
        f"✅ Telegram успішно прив'язано до акаунта {html.code(linked_uid)}.\n"
        "Усі команди (/maxes, /plans, /workout, /export) тепер працюватимуть з цим профілем."
    )
