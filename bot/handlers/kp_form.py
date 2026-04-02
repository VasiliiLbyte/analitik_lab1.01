from __future__ import annotations

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import ReplyKeyboardRemove
from aiogram.types import Message
from aiogram.types import CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder
from pathlib import Path
from decimal import Decimal
from redis.asyncio import Redis

from bot.keyboards.main import main_menu_kb
from bot.database.session import Database
from bot.services.cart_service import build_cart_service
from bot.services.kp_generator import KPDocumentMeta, KPParty, build_kp_telegram_file, render_kp_docx
from bot.states.kp_form import KPForm
from bot.utils.validators import is_back, is_cancel, normalize_text, validate_inn, validate_kpp

router = Router(name="kp_form")


def _kp_preview_kb() -> InlineKeyboardBuilder:
    b = InlineKeyboardBuilder()
    b.button(text="✅ Сгенерировать Word", callback_data="kp:generate")
    b.button(text="⬅️ Назад", callback_data="kp:back")
    b.button(text="❌ Отмена", callback_data="kp:cancel")
    b.adjust(1)
    return b


@router.message(lambda m: (m.text or "").strip().lower() in {"сформировать кп", "кп"})
async def start_kp_form(message: Message, state: FSMContext, redis: Redis) -> None:
    """
    Здесь будет FSM-форма КП на 6 шагов + предпросмотр.

    Требования:
    - «отмена» / «назад» на любом шаге
    - валидация ИНН/КПП и прочих полей
    - безопасный повторный запуск формы
    - защита при пустой корзине
    """
    user_id = message.from_user.id if message.from_user else 0
    cart = await build_cart_service(redis)
    items = await cart.get_items(user_id)
    if not items:
        await message.answer("Корзина пустая. Сначала добавьте услуги из каталога.", reply_markup=main_menu_kb())
        return

    await state.clear()
    await state.set_state(KPForm.customer_type)
    await message.answer(
        "Форма КП: шаг 1/6.\nВыберите тип заказчика: напишите «юр» или «физ».\n"
        "Можно написать «отмена» в любой момент.",
        reply_markup=ReplyKeyboardRemove(),
    )


@router.message(KPForm.customer_type)
async def kp_customer_type(message: Message, state: FSMContext) -> None:
    text = normalize_text(message.text or "")
    if is_cancel(text):
        await state.clear()
        await message.answer("Отменено.", reply_markup=main_menu_kb())
        return

    t = text.lower()
    if t in {"юр", "юл", "юридическое", "организация", "ооо", "ао"}:
        await state.update_data(customer_type="juridical")
    elif t in {"физ", "фл", "физическое", "частное лицо"}:
        await state.update_data(customer_type="physical")
    else:
        await message.answer("Не понял. Напишите «юр» или «физ».")
        return

    await state.set_state(KPForm.customer_name)
    await message.answer("Шаг 2/6. Название заказчика (организация/ФИО).")


@router.message(KPForm.customer_name)
async def kp_customer_name(message: Message, state: FSMContext) -> None:
    text = normalize_text(message.text or "")
    if is_cancel(text):
        await state.clear()
        await message.answer("Отменено.", reply_markup=main_menu_kb())
        return
    if is_back(text):
        await state.set_state(KPForm.customer_type)
        await message.answer("Шаг 1/6. Тип заказчика: «юр» или «физ».")
        return
    if len(text) < 3:
        await message.answer("Слишком коротко. Введите название/ФИО.")
        return

    await state.update_data(customer_name=text)
    await state.set_state(KPForm.customer_inn)
    await message.answer("Шаг 3/6. ИНН заказчика (10 или 12 цифр).")


@router.message(KPForm.customer_inn)
async def kp_customer_inn(message: Message, state: FSMContext) -> None:
    text = normalize_text(message.text or "")
    if is_cancel(text):
        await state.clear()
        await message.answer("Отменено.", reply_markup=main_menu_kb())
        return
    if is_back(text):
        await state.set_state(KPForm.customer_name)
        await message.answer("Шаг 2/6. Название заказчика (организация/ФИО).")
        return

    if not validate_inn(text):
        await message.answer("ИНН невалидный. Введите 10 или 12 цифр (можно без пробелов).")
        return

    await state.update_data(customer_inn=text)
    data = await state.get_data()
    if data.get("customer_type") == "juridical":
        await state.set_state(KPForm.customer_kpp)
        await message.answer("Шаг 4/6. КПП заказчика (9 цифр).")
    else:
        # For physical, skip KPP.
        await state.update_data(customer_kpp=None)
        await state.set_state(KPForm.customer_address)
        await message.answer("Шаг 5/6. Адрес/контакты заказчика.")


@router.message(KPForm.customer_kpp)
async def kp_customer_kpp(message: Message, state: FSMContext) -> None:
    text = normalize_text(message.text or "")
    if is_cancel(text):
        await state.clear()
        await message.answer("Отменено.", reply_markup=main_menu_kb())
        return
    if is_back(text):
        await state.set_state(KPForm.customer_inn)
        await message.answer("Шаг 3/6. ИНН заказчика (10 или 12 цифр).")
        return

    if not validate_kpp(text):
        await message.answer("КПП невалидный. Введите 9 цифр.")
        return

    await state.update_data(customer_kpp=text)
    await state.set_state(KPForm.customer_address)
    await message.answer("Шаг 5/6. Адрес/контакты заказчика.")


@router.message(KPForm.customer_address)
async def kp_customer_address(message: Message, state: FSMContext) -> None:
    text = normalize_text(message.text or "")
    if is_cancel(text):
        await state.clear()
        await message.answer("Отменено.", reply_markup=main_menu_kb())
        return
    if is_back(text):
        data = await state.get_data()
        if data.get("customer_type") == "juridical":
            await state.set_state(KPForm.customer_kpp)
            await message.answer("Шаг 4/6. КПП заказчика (9 цифр).")
        else:
            await state.set_state(KPForm.customer_inn)
            await message.answer("Шаг 3/6. ИНН заказчика (10 или 12 цифр).")
        return
    if len(text) < 5:
        await message.answer("Слишком коротко. Введите адрес/контакты.")
        return

    await state.update_data(customer_address=text)
    await state.set_state(KPForm.kp_meta)
    await message.answer(
        "Шаг 6/6. Метаданные КП.\n"
        "Напишите одной строкой: «номер=61; дата=27.03.2026; скидка=0».\n"
        "Скидка опциональна.",
    )


@router.message(KPForm.kp_meta)
async def kp_meta(message: Message, state: FSMContext) -> None:
    text = normalize_text(message.text or "")
    if is_cancel(text):
        await state.clear()
        await message.answer("Отменено.", reply_markup=main_menu_kb())
        return
    if is_back(text):
        await state.set_state(KPForm.customer_address)
        await message.answer("Шаг 5/6. Адрес/контакты заказчика.")
        return

    # Minimal parser; robust parsing will be improved when wiring KP generator.
    parts = [p.strip() for p in re.split(r"[;]+", text) if p.strip()]
    meta: dict[str, str] = {}
    for p in parts:
        if "=" in p:
            k, v = p.split("=", 1)
            meta[k.strip().lower()] = v.strip()

    kp_number = meta.get("номер") or meta.get("no") or meta.get("номеркп")
    kp_date = meta.get("дата") or meta.get("date")
    discount = meta.get("скидка") or meta.get("discount")

    await state.update_data(kp_number=kp_number, kp_date=kp_date, discount=discount)
    data = await state.get_data()

    # Preview
    await state.set_state(KPForm.preview)
    await message.answer(
        "Предпросмотр КП:\n"
        f"- Заказчик: {data.get('customer_name')}\n"
        f"- ИНН: {data.get('customer_inn')}\n"
        f"- КПП: {data.get('customer_kpp')}\n"
        f"- Адрес: {data.get('customer_address')}\n"
        f"- №КП: {data.get('kp_number')}\n"
        f"- Дата: {data.get('kp_date')}\n"
        f"- Скидка: {data.get('discount')}\n\n"
        "Подтвердите генерацию Word-файла:",
        reply_markup=_kp_preview_kb().as_markup(),
    )


@router.callback_query(lambda c: (c.data or "").startswith("kp:"))
async def kp_preview_callbacks(query: CallbackQuery, state: FSMContext, redis: Redis) -> None:
    if not query.from_user:
        await query.answer("Не удалось определить пользователя.", show_alert=True)
        return

    action = (query.data or "").split(":", 1)[-1]
    if action == "cancel":
        await state.clear()
        await query.message.answer("Отменено.", reply_markup=main_menu_kb())
        await query.answer()
        return

    if action == "back":
        await state.set_state(KPForm.kp_meta)
        await query.message.answer("Шаг 6/6. Метаданные КП: «номер=61; дата=27.03.2026; скидка=0».")
        await query.answer()
        return

    if action != "generate":
        await query.answer()
        return

    data = await state.get_data()
    customer = KPParty(
        name=str(data.get("customer_name") or ""),
        inn=str(data.get("customer_inn") or ""),
        kpp=(str(data.get("customer_kpp")) if data.get("customer_kpp") else None),
        address=str(data.get("customer_address") or ""),
    )
    meta = KPDocumentMeta(
        kp_number=str(data.get("kp_number") or "—"),
        kp_date=str(data.get("kp_date") or "—"),
        discount_amount=None,
    )
    # Discount is optional. We interpret it as an абсолютная сумма (как в примере №61).
    try:
        if data.get("discount"):
            meta = KPDocumentMeta(
                kp_number=meta.kp_number,
                kp_date=meta.kp_date,
                discount_amount=Decimal(str(data.get("discount")).replace(" ", "").replace(",", ".")),
            )
    except Exception:
        pass

    cart = await build_cart_service(redis)
    user_id = query.from_user.id
    items = await cart.get_items(user_id)
    if not items:
        await query.answer("Корзина пустая.", show_alert=True)
        return
    totals = await cart.compute_totals(user_id)

    template_path = (Path(__file__).resolve().parents[1] / "templates" / "kp_template.docx").resolve()
    try:
        docx_bytes = render_kp_docx(
            template_path=template_path,
            customer=customer,
            meta=meta,
            items=items,
            totals=totals,
        )
    except Exception:
        await query.answer("Ошибка генерации Word. Попробуйте ещё раз.", show_alert=True)
        return

    filename = f"KP_{meta.kp_number}_{meta.kp_date}.docx".replace(" ", "_")
    tg_file = build_kp_telegram_file(docx_bytes, filename=filename)
    await query.message.answer_document(tg_file)

    # Persist last order snapshot and then clear cart after successful КП (requirements).
    db: Database | None = query.bot.dispatcher.get("db")  # type: ignore[attr-defined]
    if db is not None:
        async with db.sessionmaker() as session:
            async with session.begin():
                await cart.save_last_order_snapshot(session, tg_id=user_id)

    await cart.clear(user_id)
    await state.clear()
    await query.message.answer("КП отправлено. Корзина очищена.", reply_markup=main_menu_kb())
    await query.answer("Готово")

