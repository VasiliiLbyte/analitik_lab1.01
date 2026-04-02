from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bot.keyboards.main import main_menu_kb

router = Router(name="start")


@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext) -> None:
    """
    /start должен быть безопасен в ЛЮБОЙ момент:
    - в середине FSM-формы
    - после перезапуска бота
    - при потере Redis (FSM storage)

    Поэтому мы всегда сбрасываем состояние и возвращаем пользователя в «чистую» точку входа.
    """

    # Даже если Redis/FSM уже «битый», этот вызов должен быть best-effort.
    try:
        await state.clear()
    except Exception:
        # Глобальный error handler все равно залогирует, если что-то реально падает.
        pass

    await message.answer(
        "Здравствуйте! Я помощник лаборатории Аналитик.Лаб.\n"
        "Опишите, что вам нужно (например: «КП на анализ воды: БПК5, ХПК, нефтепродукты»), "
        "или используйте кнопки.",
        reply_markup=main_menu_kb(),
    )

