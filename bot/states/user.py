from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class UserState(StatesGroup):
    """
    Общие пользовательские состояния (вне формы КП).

    Здесь будут состояния для:
    - навигации по каталогу (категория/страница)
    - точного управления корзиной через сообщения
    - сценариев «повторить заказ», «очистить», и т.п.
    """

    idle = State()

