from __future__ import annotations

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup


def main_menu_kb() -> ReplyKeyboardMarkup:
    """
    Главная reply-клавиатура (быстрые действия).

    Это часть «гибридного режима»: пользователь может писать свободным текстом,
    но ключевые сценарии доступны одной кнопкой.
    """

    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="Каталог услуг"),
                KeyboardButton(text="Корзина"),
            ],
            [
                KeyboardButton(text="Сформировать КП"),
                KeyboardButton(text="Повторить последний заказ"),
            ],
            [KeyboardButton(text="Помощь")],
        ],
        resize_keyboard=True,
        input_field_placeholder="Напишите запрос или выберите действие…",
    )

