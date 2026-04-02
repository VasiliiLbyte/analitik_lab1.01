from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

from aiogram import BaseMiddleware
from aiogram.fsm.context import FSMContext
from aiogram.types import Message


@dataclass(frozen=True)
class _UserThrottleState:
    last_ts: float
    last_text: str
    repeat_count: int
    muted_until_ts: float


class AntiFloodMiddleware(BaseMiddleware):
    """
    Anti-flood + basic anti-spam protections.

    Requirements covered:
    - 1 message per 1.5 sec (soft throttle)
    - repeated identical messages (>3) detection
    - 50+ identical messages -> temporary mute
    - overly long messages (>2000) -> blocked early

    Design goal:
    - The bot must never crash because of message volume or garbage content.
    - Apply backpressure gently: warn, then temporarily ignore.
    """

    def __init__(self, min_interval_sec: float = 1.5) -> None:
        self._min_interval_sec = min_interval_sec
        self._state_by_user: dict[int, _UserThrottleState] = {}

    async def __call__(
        self,
        handler: Any,
        event: Message,
        data: dict[str, Any],
    ) -> Any:
        if not event.from_user:
            return await handler(event, data)

        user_id = event.from_user.id
        now = time.monotonic()

        raw_text = (event.text or event.caption or "").strip()
        if raw_text and len(raw_text) > 2000:
            await event.answer(
                "Сообщение слишком длинное (>2000). Пожалуйста, напишите короче или используйте кнопки меню."
            )
            return None

        prev = self._state_by_user.get(
            user_id,
            _UserThrottleState(
                last_ts=0.0, last_text="", repeat_count=0, muted_until_ts=0.0
            ),
        )

        if prev.muted_until_ts > now:
            # Ignore quietly: do not amplify spam with responses.
            return None

        if now - prev.last_ts < self._min_interval_sec:
            # Soft throttle.
            await event.answer("Слишком часто. Подождите 1–2 секунды и повторите.")
            self._state_by_user[user_id] = _UserThrottleState(
                last_ts=now,
                last_text=prev.last_text,
                repeat_count=prev.repeat_count,
                muted_until_ts=prev.muted_until_ts,
            )
            return None

        is_repeat = bool(raw_text) and raw_text == prev.last_text
        repeat_count = prev.repeat_count + 1 if is_repeat else 1

        muted_until = prev.muted_until_ts
        if is_repeat and repeat_count >= 50:
            muted_until = now + 60.0  # 1 minute mute

        self._state_by_user[user_id] = _UserThrottleState(
            last_ts=now,
            last_text=raw_text if raw_text else prev.last_text,
            repeat_count=repeat_count,
            muted_until_ts=muted_until,
        )

        if is_repeat and repeat_count == 4:
            await event.answer("Похоже, вы повторяете одно и то же. Используйте /start или кнопки меню.")

        return await handler(event, data)


class FSMExpiryMiddleware(BaseMiddleware):
    """
    FSM safety guard:
    - If user has an active FSM state older than `ttl_seconds`, we reset it.

    Covers scenarios:
    - FSM session expiry (>24h)
    - partial recovery after restart (stale state data)
    """

    def __init__(self, ttl_seconds: float = 24 * 60 * 60) -> None:
        self._ttl_seconds = ttl_seconds
        self._log = logging.getLogger("bot.fsm_expiry")

    async def __call__(self, handler: Any, event: Message, data: dict[str, Any]) -> Any:
        state: FSMContext | None = data.get("state")
        if state is None:
            return await handler(event, data)

        now = time.time()
        try:
            payload = await state.get_data()
        except Exception:
            # If storage is broken, do not crash the bot.
            return await handler(event, data)

        started_at = payload.get("_fsm_started_at")
        last_touch = payload.get("_fsm_last_touch_at")

        # Initialize timestamps for new flows.
        if started_at is None:
            try:
                await state.update_data(_fsm_started_at=now, _fsm_last_touch_at=now)
            except Exception:
                pass
            return await handler(event, data)

        # Expire stale state.
        try:
            age = now - float(last_touch or started_at)
        except Exception:
            age = 0.0

        if age > self._ttl_seconds:
            try:
                await state.clear()
            except Exception:
                pass
            try:
                await event.answer("Сессия формы истекла (>24 ч). Я сбросил состояние. Нажмите /start и начните заново.")
            except Exception:
                pass
            self._log.info("FSM expired and cleared")
            return None

        # Touch timestamp.
        try:
            await state.update_data(_fsm_last_touch_at=now)
        except Exception:
            pass

        return await handler(event, data)

