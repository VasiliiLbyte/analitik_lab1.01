from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from bot.keyboards.main import main_menu_kb

router = Router(name="faq")


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    """
    Справка должна работать всегда и не зависеть от FSM/корзины.
    """
    await message.answer(
        "Помощь:\n"
        "- Напишите свободным текстом, что нужно сделать (80% сценариев).\n"
        "- Или используйте кнопки (каталог/корзина/КП).\n\n"
        "Команды:\n"
        "- /start — начать заново (сброс состояния)\n"
        "- /help — помощь\n",
        reply_markup=main_menu_kb(),
    )

