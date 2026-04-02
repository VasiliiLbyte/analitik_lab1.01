from __future__ import annotations

from dataclasses import dataclass

from aiogram.filters.callback_data import CallbackData
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.services.price_loader import PriceCategory, PriceList


class CatalogCb(CallbackData, prefix="cat"):
    action: str
    category_id: str | None = None
    page: int | None = None
    service_id: str | None = None


@dataclass(frozen=True)
class Page:
    items: list[str]
    page: int
    pages: int


def _paginate(items: list[str], page: int, per_page: int) -> Page:
    safe_per_page = max(1, per_page)
    total = len(items)
    pages = max(1, (total + safe_per_page - 1) // safe_per_page)
    safe_page = max(1, min(page, pages))
    start = (safe_page - 1) * safe_per_page
    end = start + safe_per_page
    return Page(items=items[start:end], page=safe_page, pages=pages)


def categories_kb(price_list: PriceList) -> InlineKeyboardBuilder:
    """
    Inline клавиатура списка категорий из прейскуранта.
    """
    b = InlineKeyboardBuilder()
    for cat in price_list.categories:
        b.button(
            text=cat.name[:60],
            callback_data=CatalogCb(action="open_category", category_id=cat.id).pack(),
        )
    b.adjust(1)
    return b


def services_kb(category: PriceCategory, page: int = 1, per_page: int = 10) -> InlineKeyboardBuilder:
    """
    Inline клавиатура списка услуг внутри категории + пагинация.
    """
    b = InlineKeyboardBuilder()
    names = [svc.id for svc in category.services]
    pg = _paginate(names, page=page, per_page=per_page)

    for service_id in pg.items:
        svc = next((s for s in category.services if s.id == service_id), None)
        if not svc:
            continue
        price = f"{svc.price_without_vat:.2f}".replace(".", ",") if svc.price_without_vat is not None else "3%/расчёт"
        b.button(
            text=f"{svc.name[:45]} — {price}",
            callback_data=CatalogCb(action="add_to_cart", category_id=category.id, service_id=svc.id).pack(),
        )

    # Navigation
    nav = InlineKeyboardBuilder()
    if pg.pages > 1:
        if pg.page > 1:
            nav.button(
                text="← Назад",
                callback_data=CatalogCb(action="open_category", category_id=category.id, page=pg.page - 1).pack(),
            )
        nav.button(
            text=f"{pg.page}/{pg.pages}",
            callback_data=CatalogCb(action="noop", category_id=category.id, page=pg.page).pack(),
        )
        if pg.page < pg.pages:
            nav.button(
                text="Вперёд →",
                callback_data=CatalogCb(action="open_category", category_id=category.id, page=pg.page + 1).pack(),
            )
        nav.adjust(3)
        b.attach(nav)

    b.button(text="⬅️ К категориям", callback_data=CatalogCb(action="open_catalog").pack())
    b.adjust(1)
    return b

