from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from redis.asyncio import Redis

from pathlib import Path

from bot.services.price_loader import PriceList, PriceService, ServiceIndex, build_index, load_price_list
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.models import Order, OrderItem, User


def _q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class CartItem:
    service_id: str
    name: str
    unit: str
    qty: Decimal
    price_without_vat: Decimal

    @property
    def amount_without_vat(self) -> Decimal:
        return _q2(self.qty * self.price_without_vat)


@dataclass(frozen=True)
class CartTotals:
    subtotal_without_vat: Decimal
    protocols_fee_without_vat: Decimal
    total_without_vat: Decimal
    vat_rate: Decimal
    vat_amount: Decimal
    total_with_vat: Decimal


class CartService:
    """
    Redis-backed cart.

    Key requirements:
    - Deduplicate adds (button + free text)
    - Auto-add 3% protocols fee based on subtotal (computed line)
    - VAT 5% on totals (as in КП examples)
    - Bot must never crash if Redis data is missing/corrupt
    """

    def __init__(
        self,
        redis: Redis,
        price_list: PriceList,
        protocols_service_name: str = "Оформление протоколов (3% от сметной стоимости)",
        protocols_percent: Decimal = Decimal("0.03"),
    ) -> None:
        self._redis = redis
        self._price_list = price_list
        self._index: ServiceIndex = build_index(price_list)
        self._protocols_service_name = protocols_service_name
        self._protocols_percent = protocols_percent

    @staticmethod
    def _cart_key(user_id: int) -> str:
        return f"cart:{user_id}"

    async def get_items(self, user_id: int) -> list[CartItem]:
        raw = await self._redis.get(self._cart_key(user_id))
        if not raw:
            return []
        try:
            data = json.loads(raw)
            items: list[CartItem] = []
            for it in data.get("items", []):
                items.append(
                    CartItem(
                        service_id=str(it["service_id"]),
                        name=str(it["name"]),
                        unit=str(it.get("unit") or "шт"),
                        qty=Decimal(str(it["qty"])),
                        price_without_vat=Decimal(str(it["price_without_vat"])),
                    )
                )
            return items
        except Exception:
            # Corrupt cart -> reset to keep bot operational
            await self._redis.delete(self._cart_key(user_id))
            return []

    async def set_items(self, user_id: int, items: list[CartItem]) -> None:
        payload = {
            "items": [
                {
                    "service_id": i.service_id,
                    "name": i.name,
                    "unit": i.unit,
                    "qty": str(i.qty),
                    "price_without_vat": str(i.price_without_vat),
                }
                for i in items
            ]
        }
        await self._redis.set(self._cart_key(user_id), json.dumps(payload, ensure_ascii=False))

    async def clear(self, user_id: int) -> None:
        await self._redis.delete(self._cart_key(user_id))

    def _service_by_id(self, service_id: str) -> PriceService | None:
        return self._index.by_id.get(service_id)

    def resolve_service_id(self, user_text: str) -> str | None:
        """
        Resolve user input (normalized) into a known service_id.
        This is used both by buttons and free-text intent (dedupe).
        """
        key = user_text.strip().lower()
        key = " ".join(key.split())
        return self._index.by_alias.get(key)

    async def add_service(self, user_id: int, service_id: str, qty: int | Decimal = 1) -> list[CartItem]:
        svc = self._service_by_id(service_id)
        if not svc or svc.price_without_vat is None:
            return await self.get_items(user_id)

        qty_d = Decimal(str(qty))
        if qty_d <= 0:
            return await self.get_items(user_id)

        items = await self.get_items(user_id)

        # Deduplicate by service_id: increment qty, not duplicate rows.
        updated: list[CartItem] = []
        found = False
        for it in items:
            if it.service_id == service_id:
                updated.append(
                    CartItem(
                        service_id=it.service_id,
                        name=it.name,
                        unit=it.unit,
                        qty=_q2(it.qty + qty_d),
                        price_without_vat=it.price_without_vat,
                    )
                )
                found = True
            else:
                updated.append(it)

        if not found:
            updated.append(
                CartItem(
                    service_id=service_id,
                    name=svc.name,
                    unit=svc.unit or "шт",
                    qty=_q2(qty_d),
                    price_without_vat=_q2(Decimal(str(svc.price_without_vat))),
                )
            )

        await self.set_items(user_id, updated)
        return updated

    async def remove_service(self, user_id: int, service_id: str) -> list[CartItem]:
        items = await self.get_items(user_id)
        updated = [it for it in items if it.service_id != service_id]
        await self.set_items(user_id, updated)
        return updated

    async def compute_totals(self, user_id: int) -> CartTotals:
        items = await self.get_items(user_id)

        subtotal = _q2(sum((it.amount_without_vat for it in items), Decimal("0")))
        protocols_fee = _q2(subtotal * self._protocols_percent) if subtotal > 0 else Decimal("0.00")
        total_wo_vat = _q2(subtotal + protocols_fee)
        vat_rate = Decimal(str(self._price_list.vat_rate))
        vat_amount = _q2(total_wo_vat * vat_rate) if total_wo_vat > 0 else Decimal("0.00")
        total_w_vat = _q2(total_wo_vat + vat_amount)

        return CartTotals(
            subtotal_without_vat=subtotal,
            protocols_fee_without_vat=protocols_fee,
            total_without_vat=total_wo_vat,
            vat_rate=vat_rate,
            vat_amount=vat_amount,
            total_with_vat=total_w_vat,
        )

    async def save_last_order_snapshot(self, session: AsyncSession, *, tg_id: int) -> Order | None:
        """
        Persist latest cart snapshot to DB.

        Used for:
        - repeat last order
        - recovery after restart / Redis loss
        """
        items = await self.get_items(tg_id)
        if not items:
            return None
        totals = await self.compute_totals(tg_id)

        user_res = await session.execute(select(User).where(User.tg_id == tg_id))
        user = user_res.scalar_one_or_none()
        if not user:
            user = User(tg_id=tg_id)
            session.add(user)
            await session.flush()

        order = Order(
            user_id=user.id,
            total_without_vat=str(totals.total_without_vat),
            vat_amount=str(totals.vat_amount),
            total_with_vat=str(totals.total_with_vat),
            note=None,
        )
        session.add(order)
        await session.flush()

        for it in items:
            session.add(
                OrderItem(
                    order_id=order.id,
                    service_id=it.service_id,
                    name=it.name,
                    unit=it.unit,
                    qty=str(it.qty),
                    price_without_vat=str(it.price_without_vat),
                )
            )

        return order

    async def restore_last_order_to_cart(self, session: AsyncSession, *, tg_id: int) -> bool:
        """
        Load last order from DB and restore it into Redis cart.
        """
        user_res = await session.execute(select(User).where(User.tg_id == tg_id))
        user = user_res.scalar_one_or_none()
        if not user:
            return False

        order_res = await session.execute(
            select(Order).where(Order.user_id == user.id).order_by(Order.created_at.desc()).limit(1)
        )
        order = order_res.scalar_one_or_none()
        if not order:
            return False

        items_res = await session.execute(
            select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.id.asc())
        )
        db_items = list(items_res.scalars().all())
        if not db_items:
            return False

        restored = [
            CartItem(
                service_id=i.service_id,
                name=i.name,
                unit=i.unit,
                qty=Decimal(i.qty),
                price_without_vat=Decimal(i.price_without_vat),
            )
            for i in db_items
        ]
        await self.set_items(tg_id, restored)
        return True


async def build_cart_service(redis: Redis) -> CartService:
    """
    Factory with safe defaults:
    - loads JSON from `bot/data/preyskurant_2026.json`
    - if empty, builds from `ПРЕЙСКУРАНТ на 2026 год.pdf` in project root
    """
    data_path = Path(__file__).resolve().parents[1] / "data" / "preyskurant_2026.json"
    pdf_path = Path(__file__).resolve().parents[2] / "ПРЕЙСКУРАНТ на 2026 год.pdf"

    price_list = load_price_list(data_path=data_path, fallback_pdf_path=pdf_path if pdf_path.exists() else None)
    return CartService(redis=redis, price_list=price_list)

