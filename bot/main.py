from __future__ import annotations

import asyncio
import logging
import sys
from typing import Any
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.types import ErrorEvent
from redis.asyncio import Redis

from bot.config import load_settings
from bot.handlers.cart import router as cart_router
from bot.handlers.faq import router as faq_router
from bot.handlers.free_text import router as free_text_router
from bot.handlers.kp_form import router as kp_form_router
from bot.handlers.services import router as services_router
from bot.handlers.start import router as start_router
from bot.middleware.anti_flood import AntiFloodMiddleware, FSMExpiryMiddleware
from bot.services.price_loader import build_index, load_price_list
from bot.database.session import create_db


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        stream=sys.stdout,
    )


async def _on_error(event: ErrorEvent) -> None:
    """
    Global error handler.

    The bot must not crash on user input or transient errors.
    """
    logger = logging.getLogger("bot.error")

    update = event.update
    exception = event.exception

    # Avoid leaking sensitive data; still log enough context to debug.
    logger.exception(
        "Unhandled error: update=%s exception=%s",
        update.model_dump(exclude_none=True) if update else None,
        repr(exception),
    )

    # Best-effort user notification if we can reach the chat.
    try:
        if update and update.message:
            await update.message.answer(
                "Произошла ошибка при обработке сообщения. Попробуйте ещё раз или отправьте /start."
            )
    except (TelegramBadRequest, TelegramNetworkError):
        return
    except Exception:
        logger.exception("Failed to notify user about error")


async def main() -> None:
    settings = load_settings()
    _setup_logging(settings.log_level)

    logger = logging.getLogger("bot.startup")
    logger.info("Starting bot...")

    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    storage = RedisStorage(redis=redis)

    bot = Bot(token=settings.bot_token, parse_mode=ParseMode.HTML)
    dp = Dispatcher(storage=storage)
    dp["redis"] = redis

    db = create_db(settings.database_url)
    dp["db"] = db

    # Load 2026 price list (JSON first; fallback to PDF if JSON is empty).
    data_path = (Path(__file__).resolve().parent / "data" / "preyskurant_2026.json").resolve()
    pdf_path = (Path(__file__).resolve().parents[1] / "ПРЕЙСКУРАНТ на 2026 год.pdf").resolve()
    price_list = load_price_list(data_path=data_path, fallback_pdf_path=pdf_path if pdf_path.exists() else None)
    dp["price_list"] = price_list
    dp["price_index"] = build_index(price_list)

    # Middleware: anti-flood + anti-spam protections.
    dp.message.middleware(AntiFloodMiddleware(min_interval_sec=1.5))
    dp.message.middleware(FSMExpiryMiddleware(ttl_seconds=24 * 60 * 60))

    # Routers order: start first (so /start works anytime), then functional flows.
    dp.include_router(start_router)
    dp.include_router(services_router)
    dp.include_router(cart_router)
    dp.include_router(kp_form_router)
    dp.include_router(faq_router)
    dp.include_router(free_text_router)  # last: catches free text

    dp.errors.register(_on_error)

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()
        await redis.aclose()
        await db.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

