from __future__ import annotations

from aiogram import Router
from aiogram.types import CallbackQuery
from aiogram.types import Message
from redis.asyncio import Redis

from bot.keyboards.main import main_menu_kb
from bot.keyboards.categories import CatalogCb, categories_kb, services_kb
from bot.services.cart_service import build_cart_service
from bot.services.price_loader import PriceCategory, PriceList

router = Router(name="services")


@router.message(lambda m: (m.text or "").strip().lower() in {"каталог услуг", "каталог"})
async def open_catalog(message: Message, price_list: PriceList) -> None:
    """
    Показ категорий прейскуранта 2026 (inline).
    """

    if not price_list or not price_list.categories:
        await message.answer(
            "Каталог пока не загружен. Попробуйте /start или напишите запрос текстом.",
            reply_markup=main_menu_kb(),
        )
        return

    await message.answer(
        "Категории услуг (прейскурант 2026):",
        reply_markup=main_menu_kb(),
    )
    await message.answer(
        "Выберите категорию:",
        reply_markup=categories_kb(price_list).as_markup(),
    )


@router.callback_query(CatalogCb.filter())
async def catalog_callbacks(
    query: CallbackQuery,
    callback_data: CatalogCb,
    price_list: PriceList,
    redis: Redis,
) -> None:

    if callback_data.action == "noop":
        await query.answer()
        return

    if callback_data.action == "open_catalog":
        await query.message.edit_text(
            "Выберите категорию:",
            reply_markup=categories_kb(price_list).as_markup(),
        )
        await query.answer()
        return

    if callback_data.action == "open_category":
        category_id = callback_data.category_id
        if not category_id:
            await query.answer("Категория не найдена.", show_alert=True)
            return
        cat = next((c for c in price_list.categories if c.id == category_id), None)
        if not cat:
            await query.answer("Категория не найдена.", show_alert=True)
            return
        page = callback_data.page or 1
        await query.message.edit_text(
            f"Категория: {cat.name}\nНажмите на услугу, чтобы добавить в корзину:",
            reply_markup=services_kb(cat, page=page).as_markup(),
        )
        await query.answer()
        return

    if callback_data.action == "add_to_cart":
        if not query.from_user:
            await query.answer("Не удалось определить пользователя.", show_alert=True)
            return
        service_id = callback_data.service_id
        if not service_id:
            await query.answer("Услуга не найдена.", show_alert=True)
            return
        cart = await build_cart_service(redis)
        await cart.add_service(query.from_user.id, service_id=service_id, qty=1)
        await query.answer("Добавлено в корзину")
        return
        await cart.add_service(query.from_user.id, service_id=service_id, qty=1)
        await query.answer("Добавлено в корзину")
        return

    await query.answer()

