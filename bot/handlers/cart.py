from __future__ import annotations

from aiogram import Router
from aiogram.types import CallbackQuery
from aiogram.types import Message
from redis.asyncio import Redis

from bot.keyboards.main import main_menu_kb
from bot.keyboards.cart import CartCb, cart_kb
from bot.database.session import Database
from bot.services.cart_service import build_cart_service

router = Router(name="cart")


@router.message(lambda m: (m.text or "").strip().lower() in {"корзина"})
async def show_cart(message: Message, redis: Redis) -> None:
    """
    Полноценная корзина хранится в Redis.

    Здесь мы показываем пользователю текущие позиции и итоги,
    включая вычисляемую строку 3% «Оформление протоколов» и НДС 5%.
    """
    cart = await build_cart_service(redis)
    user_id = message.from_user.id if message.from_user else 0
    items = await cart.get_items(user_id)
    totals = await cart.compute_totals(user_id)

    if not items:
        await message.answer("Корзина пустая.", reply_markup=main_menu_kb())
        return

    lines: list[str] = ["Ваша корзина:"]
    for idx, it in enumerate(items, start=1):
        lines.append(f"{idx}) {it.name} — {it.qty} {it.unit} × {it.price_without_vat} = {it.amount_without_vat} (без НДС)")

    lines.append("")
    lines.append(f"Подытог (без НДС): {totals.subtotal_without_vat}")
    lines.append(f"Оформление протоколов (3%): {totals.protocols_fee_without_vat}")
    lines.append(f"Итого (без НДС): {totals.total_without_vat}")
    lines.append(f"НДС 5%: {totals.vat_amount}")
    lines.append(f"Итого с НДС: {totals.total_with_vat}")

    await message.answer("\n".join(lines), reply_markup=main_menu_kb())
    await message.answer("Управление корзиной:", reply_markup=cart_kb(items).as_markup())


@router.message(lambda m: (m.text or "").strip().lower() in {"повторить последний заказ"})
async def repeat_last_order(message: Message, redis: Redis) -> None:
    db: Database | None = message.bot.dispatcher.get("db")  # type: ignore[attr-defined]
    if db is None:
        await message.answer("База данных недоступна. Попробуйте позже.", reply_markup=main_menu_kb())
        return

    user_id = message.from_user.id if message.from_user else 0
    cart = await build_cart_service(redis)
    async with db.sessionmaker() as session:
        ok = await cart.restore_last_order_to_cart(session, tg_id=user_id)

    if not ok:
        await message.answer("Нет предыдущих заказов для повтора.", reply_markup=main_menu_kb())
        return

    await message.answer("Последний заказ восстановлен в корзину.", reply_markup=main_menu_kb())
    await show_cart(message, redis)


@router.callback_query(CartCb.filter())
async def cart_callbacks(query: CallbackQuery, callback_data: CartCb, redis: Redis) -> None:
    if not query.from_user:
        await query.answer("Не удалось определить пользователя.", show_alert=True)
        return

    cart = await build_cart_service(redis)
    user_id = query.from_user.id

    if callback_data.action == "noop":
        await query.answer()
        return

    if callback_data.action == "page":
        page = callback_data.page or 1
        items = await cart.get_items(user_id)
        if not items:
            await query.message.edit_text("Корзина пустая.")
            await query.answer()
            return
        await query.message.edit_text("Управление корзиной:", reply_markup=cart_kb(items, page=page).as_markup())
        await query.answer()
        return

    if callback_data.action == "remove":
        if not callback_data.service_id:
            await query.answer("Позиция не найдена.", show_alert=True)
            return
        await cart.remove_service(user_id, callback_data.service_id)
        items = await cart.get_items(user_id)
        if not items:
            await query.message.edit_text("Корзина пустая.")
            await query.answer("Удалено")
            return
        page = callback_data.page or 1
        await query.message.edit_text("Управление корзиной:", reply_markup=cart_kb(items, page=page).as_markup())
        await query.answer("Удалено")
        return

    if callback_data.action == "clear":
        await cart.clear(user_id)
        await query.message.edit_text("Корзина очищена.")
        await query.answer("Готово")
        return

    if callback_data.action == "make_kp":
        items = await cart.get_items(user_id)
        if not items:
            await query.answer("Корзина пустая.", show_alert=True)
            return
        await query.answer("Переходим к форме КП…")
        await query.message.answer("Нажмите «Сформировать КП» в меню или напишите «КП».")
        return

    await query.answer()

