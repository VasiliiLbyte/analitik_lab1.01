from __future__ import annotations

from dataclasses import dataclass

from aiogram.filters.callback_data import CallbackData
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.services.cart_service import CartItem


class CartCb(CallbackData, prefix="cart"):
    action: str
    service_id: str | None = None
    page: int | None = None


@dataclass(frozen=True)
class Page:
    items: list[CartItem]
    page: int
    pages: int


def _paginate(items: list[CartItem], page: int, per_page: int) -> Page:
    safe_per_page = max(1, per_page)
    total = len(items)
    pages = max(1, (total + safe_per_page - 1) // safe_per_page)
    safe_page = max(1, min(page, pages))
    start = (safe_page - 1) * safe_per_page
    end = start + safe_per_page
    return Page(items=items[start:end], page=safe_page, pages=pages)


def cart_kb(items: list[CartItem], page: int = 1, per_page: int = 8) -> InlineKeyboardBuilder:
    """
    Inline управление корзиной:
    - удалить конкретную позицию
    - очистить корзину
    - перейти к формированию КП
    - пагинация по позициям (чтобы не превышать лимиты Telegram)
    """
    b = InlineKeyboardBuilder()
    pg = _paginate(items, page=page, per_page=per_page)

    for it in pg.items:
        b.button(
            text=f"❌ {it.name[:48]}",
            callback_data=CartCb(action="remove", service_id=it.service_id, page=pg.page).pack(),
        )

    if pg.pages > 1:
        nav = InlineKeyboardBuilder()
        if pg.page > 1:
            nav.button(text="←", callback_data=CartCb(action="page", page=pg.page - 1).pack())
        nav.button(text=f"{pg.page}/{pg.pages}", callback_data=CartCb(action="noop", page=pg.page).pack())
        if pg.page < pg.pages:
            nav.button(text="→", callback_data=CartCb(action="page", page=pg.page + 1).pack())
        nav.adjust(3)
        b.attach(nav)

    b.button(text="🧹 Очистить корзину", callback_data=CartCb(action="clear").pack())
    b.button(text="📄 Сформировать КП", callback_data=CartCb(action="make_kp").pack())
    b.adjust(1)
    return b

