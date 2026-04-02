from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from aiogram.types import BufferedInputFile
from docxtpl import DocxTemplate
from num2words import num2words

from bot.services.cart_service import CartItem, CartTotals


@dataclass(frozen=True)
class KPParty:
    name: str
    inn: str
    kpp: str | None
    address: str


@dataclass(frozen=True)
class KPDocumentMeta:
    kp_number: str
    kp_date: str
    discount_amount: Decimal | None = None


def _rub_kop(amount: Decimal) -> tuple[int, int]:
    rub = int(amount)
    kop = int((amount - Decimal(rub)) * 100)
    return rub, kop


def amount_to_words_rub(amount: Decimal) -> str:
    """
    Сумма прописью (рубли/копейки), как в примерах КП.
    """
    rub, kop = _rub_kop(amount.quantize(Decimal("0.01")))
    rub_words = num2words(rub, lang="ru")
    kop_words = f"{kop:02d} копеек"
    # Приводим первую букву к верхнему регистру, как в PDF примерах.
    s = f"{rub_words} рублей {kop_words}"
    return s[:1].upper() + s[1:]


def ensure_kp_template(template_path: Path) -> None:
    """
    Ensure `kp_template.docx` exists.

    Since this repository may start empty, we generate a minimal template at runtime.
    The template is compatible with docxtpl and uses jinja2 constructs inside a table.
    """
    if template_path.exists():
        return

    # Build a basic .docx with placeholders and a jinja loop row.
    from docx import Document  # local import to avoid import cost when template exists

    doc = Document()

    doc.add_paragraph("Коммерческое предложение № {{ kp_number }} от {{ kp_date }} г.")

    doc.add_paragraph("Исполнитель:")
    doc.add_paragraph("Общество с ограниченной ответственностью \"АНАЛИТИК.ЛАБ\"")

    doc.add_paragraph("Заказчик: {{ customer_name }}, ИНН {{ customer_inn }}{% if customer_kpp %}, КПП {{ customer_kpp }}{% endif %}")
    doc.add_paragraph("Адрес: {{ customer_address }}")

    table = doc.add_table(rows=2, cols=7)
    hdr = table.rows[0].cells
    hdr[0].text = "№"
    hdr[1].text = "Дата"
    hdr[2].text = "Товары (работы, услуги)"
    hdr[3].text = "Кол-во"
    hdr[4].text = "Ед."
    hdr[5].text = "Цена"
    hdr[6].text = "Сумма"

    row = table.rows[1].cells
    row[0].text = "{% for r in rows %}{{ r.no }}"
    row[1].text = "{{ r.date }}"
    row[2].text = "{{ r.name }}"
    row[3].text = "{{ r.qty }}"
    row[4].text = "{{ r.unit }}"
    row[5].text = "{{ r.price }}"
    row[6].text = "{{ r.amount }}{% endfor %}"

    doc.add_paragraph("Итого: {{ total_without_vat }}")
    doc.add_paragraph("Кроме того НДС (5%): {{ vat_amount }}")
    doc.add_paragraph("ИТОГО с учетом НДС (5%): {{ total_with_vat }}")
    doc.add_paragraph("Скидка: {{ discount_amount }}")
    doc.add_paragraph("Итого с учетом скидки: {{ total_after_discount }}")
    doc.add_paragraph("Всего наименований {{ items_count }}, на сумму {{ final_total }} руб.")
    doc.add_paragraph("{{ final_total_words }}")

    template_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(template_path))


def _fmt_money(amount: Decimal) -> str:
    s = f"{amount:.2f}"
    # Russian formatting with comma for decimals
    return s.replace(".", ",")


def build_kp_rows(items: list[CartItem]) -> list[dict[str, Any]]:
    """
    Build document table rows from cart items.

    For exact reproduction (№55/№61) we'll later add category grouping and subtotal rows.
    """
    rows: list[dict[str, Any]] = []
    today = datetime.now().strftime("%d.%m.%Y")
    for idx, it in enumerate(items, start=1):
        rows.append(
            {
                "no": str(idx),
                "date": today,
                "name": it.name,
                "qty": str(it.qty),
                "unit": it.unit,
                "price": _fmt_money(it.price_without_vat),
                "amount": _fmt_money(it.amount_without_vat),
            }
        )
    return rows


def render_kp_docx(
    *,
    template_path: Path,
    customer: KPParty,
    meta: KPDocumentMeta,
    items: list[CartItem],
    totals: CartTotals,
) -> bytes:
    ensure_kp_template(template_path)

    total_with_vat = Decimal(str(totals.total_with_vat))
    discount = meta.discount_amount or Decimal("0.00")
    total_after_discount = total_with_vat - discount
    if total_after_discount < 0:
        total_after_discount = Decimal("0.00")

    final_total = total_after_discount if discount > 0 else total_with_vat
    context: dict[str, Any] = {
        "kp_number": meta.kp_number,
        "kp_date": meta.kp_date,
        "customer_name": customer.name,
        "customer_inn": customer.inn,
        "customer_kpp": customer.kpp,
        "customer_address": customer.address,
        # We include computed 3% protocols fee as a line item (as in КП examples).
        "rows": build_kp_rows(items)
        + [
            {
                "no": str(len(items) + 1),
                "date": datetime.now().strftime("%d.%m.%Y"),
                "name": "Оформление протоколов (3% от сметной стоимости)",
                "qty": "1",
                "unit": "шт",
                "price": _fmt_money(Decimal(str(totals.protocols_fee_without_vat))),
                "amount": _fmt_money(Decimal(str(totals.protocols_fee_without_vat))),
            }
        ],
        "items_count": str(len(items) + 1),
        "total_without_vat": _fmt_money(Decimal(str(totals.total_without_vat))),
        "vat_amount": _fmt_money(Decimal(str(totals.vat_amount))),
        "total_with_vat": _fmt_money(total_with_vat),
        "discount_amount": _fmt_money(discount),
        "total_after_discount": _fmt_money(total_after_discount),
        "final_total": _fmt_money(final_total),
        "final_total_words": amount_to_words_rub(final_total),
    }

    doc = DocxTemplate(str(template_path))
    doc.render(context)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def build_kp_telegram_file(docx_bytes: bytes, *, filename: str) -> BufferedInputFile:
    return BufferedInputFile(docx_bytes, filename=filename)

