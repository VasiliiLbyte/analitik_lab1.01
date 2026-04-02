from __future__ import annotations

import re

from aiogram import Router
from aiogram.types import Message
from redis.asyncio import Redis

from bot.keyboards.main import main_menu_kb
from bot.services.cart_service import build_cart_service
from bot.config import load_settings
from bot.services.llm_intent import (
    IntentResult,
    gigachat_lite_explain,
    gigachat_lite_intent_json_callable,
    recognize_intent,
)
from bot.services.price_loader import PriceList, ServiceIndex
from bot.database.session import Database

router = Router(name="free_text")


@router.message()
async def free_text_entry(
    message: Message,
    redis: Redis,
    price_list: PriceList,
    price_index: ServiceIndex,
) -> None:
    """
    Главный обработчик свободного текста (80% сценариев).

    В полноценной реализации:
    - нормализация/фильтры мусора (цифры/эмодзи/английский/опечатки/повторы)
    - вызов LLM Intent Recognizer (GigaChat Lite) с structured JSON output
    - low confidence (<0.75) -> подсказки кнопками
    - намерения: добавить услугу, показать корзину, сформировать КП, помощь, explain

    Сейчас — безопасная заглушка, чтобы бот корректно отвечал на любой ввод.
    """

    text = (message.text or "").strip()
    if not text:
        await message.answer("Я жду текстовый запрос или команду /start.", reply_markup=main_menu_kb())
        return

    # Fast garbage filters (spam/misinput scenarios)
    if len(text) > 2000:
        await message.answer("Сообщение слишком длинное. Напишите короче или используйте кнопки.", reply_markup=main_menu_kb())
        return
    if re.fullmatch(r"[0-9\\s]+", text):
        await message.answer("Похоже, это только цифры. Напишите, какие услуги нужны, или откройте каталог.", reply_markup=main_menu_kb())
        return
    if re.fullmatch(r"[^\\w\\s]+", text, flags=re.UNICODE):
        await message.answer("Похоже, это только символы/эмодзи. Напишите запрос словами.", reply_markup=main_menu_kb())
        return

    cart = await build_cart_service(redis)
    user_id = message.from_user.id if message.from_user else 0
    items = await cart.get_items(user_id)
    cart_preview = ", ".join([f"{it.name} x{it.qty}" for it in items]) if items else "(пусто)"

    settings = load_settings()
    has_gigachat = bool(settings.gigachat_client_secret or settings.gigachat_client_id)
    # Prefer single credentials string if provided via secret; otherwise build id:secret.
    credentials = (
        settings.gigachat_client_secret
        if settings.gigachat_client_secret
        else (
            f"{settings.gigachat_client_id}:{settings.gigachat_client_secret}"
            if settings.gigachat_client_id and settings.gigachat_client_secret
            else None
        )
    )

    intent: IntentResult = await recognize_intent(
        text,
        price_list=price_list,
        index=price_index,
        cart_preview=cart_preview,
        gigachat_json_callable=(
            (lambda **kwargs: gigachat_lite_intent_json_callable(  # type: ignore[misc]
                credentials=credentials or "",
                scope=settings.gigachat_scope,
                base_url=settings.gigachat_base_url,
                verify_ssl_certs=True,
                **kwargs,
            ))
            if credentials
            else None
        ),
    )

    if intent.confidence < 0.75:
        await message.answer(
            "Я не уверен, что правильно понял запрос.\n"
            "Выберите действие кнопками: «Каталог услуг», «Корзина», «Сформировать КП», или уточните запрос.",
            reply_markup=main_menu_kb(),
        )
        return

    if intent.action == "help":
        await message.answer("Нажмите «Помощь» или отправьте /help.", reply_markup=main_menu_kb())
        return

    if intent.action == "show_catalog":
        await message.answer("Открываю каталог. Нажмите «Каталог услуг».", reply_markup=main_menu_kb())
        return

    if intent.action == "show_cart":
        await message.answer("Открываю корзину. Нажмите «Корзина».", reply_markup=main_menu_kb())
        return

    if intent.action == "make_kp":
        await message.answer("Переходим к КП. Нажмите «Сформировать КП».", reply_markup=main_menu_kb())
        return

    if intent.action == "add_services":
        if not intent.services:
            await message.answer("Не нашёл услуг из прейскуранта в запросе. Откройте каталог или уточните.", reply_markup=main_menu_kb())
            return
        for sid in intent.services:
            await cart.add_service(user_id, service_id=sid, qty=1)
        await message.answer(f"Добавил в корзину: {len(intent.services)} поз.", reply_markup=main_menu_kb())
        return

    if intent.action == "remove_services":
        for sid in intent.services:
            await cart.remove_service(user_id, service_id=sid)
        await message.answer("Обновил корзину.", reply_markup=main_menu_kb())
        return

    if intent.action == "explain":
        q = (intent.explanation_query or text).strip()[:800]
        if not credentials:
            await message.answer(
                "Explain недоступен без настроенного GigaChat. Откройте «Каталог услуг» или уточните запрос.",
                reply_markup=main_menu_kb(),
            )
            return
        try:
            answer = await gigachat_lite_explain(
                query=q,
                credentials=credentials or "",
                scope=settings.gigachat_scope,
                base_url=settings.gigachat_base_url,
                verify_ssl_certs=True,
            )
        except Exception:
            await message.answer(
                "Explain временно недоступен. Откройте «Каталог услуг» или повторите позже.",
                reply_markup=main_menu_kb(),
            )
            return
        await message.answer(answer or "Не смог сформулировать объяснение. Попробуйте уточнить вопрос.", reply_markup=main_menu_kb())
        return

    if intent.action == "repeat_last_order":
        db: Database | None = message.bot.dispatcher.get("db")  # type: ignore[attr-defined]
        if db is None:
            await message.answer("База данных недоступна. Попробуйте позже.", reply_markup=main_menu_kb())
            return
        async with db.sessionmaker() as session:
            ok = await cart.restore_last_order_to_cart(session, tg_id=user_id)
        if not ok:
            await message.answer("Нет предыдущих заказов для повтора.", reply_markup=main_menu_kb())
            return
        await message.answer("Повторил последний заказ: корзина восстановлена.", reply_markup=main_menu_kb())
        return

    await message.answer(
        "Не понял запрос. Откройте «Каталог услуг» или напишите иначе.",
        reply_markup=main_menu_kb(),
    )

