from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class KPForm(StatesGroup):
    """
    FSM КП: 6 шагов + предпросмотр.

    Шаги:
    1) customer_type (юр/физ)
    2) customer_name
    3) customer_inn
    4) customer_kpp (для юрлиц)
    5) customer_address
    6) kp_meta (номер/дата/скидка как в примере №61)
    preview

    На каждом шаге должны работать команды/слова: «отмена», «назад».
    """

    customer_type = State()
    customer_name = State()
    customer_inn = State()
    customer_kpp = State()
    customer_address = State()
    kp_meta = State()
    preview = State()

