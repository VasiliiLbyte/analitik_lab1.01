from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, NamedTuple

import pdfplumber
from pydantic import BaseModel, Field


class PriceService(BaseModel):
    """
    Canonical representation of a service from the 2026 price list.

    Notes:
    - `name` must be treated as the source-of-truth label shown to users and in КП.
    - `aliases` are used ONLY for intent/search matching, never for output documents.
    """

    id: str
    name: str
    unit: str | None = None
    price_without_vat: float | None = None
    vat_rate: float = 0.05
    pricing_rule: str | None = None  # e.g. "percent_of_subtotal:0.03"
    aliases: list[str] = Field(default_factory=list)


class PriceCategory(BaseModel):
    id: str
    name: str
    services: list[PriceService] = Field(default_factory=list)


class PriceList(BaseModel):
    year: int = 2026
    vat_rate: float = 0.05
    categories: list[PriceCategory] = Field(default_factory=list)


_MONEY_RE = re.compile(r"(?P<rub>\d{1,3}(?:[ \u00A0]\d{3})*|\d+),(?P<kop>\d{1,2})")
_RANGE_RE = re.compile(r"(?P<a>\d{1,3}(?:[ \u00A0]\d{3})*|\d+)\s*[–—-]\s*(?P<b>\d{1,3}(?:[ \u00A0]\d{3})*|\d+)")
_SLASH_RE = re.compile(r"(?P<a>\d{1,3}(?:[ \u00A0]\d{3})*|\d+)(?:,(?P<ak>\d{1,2}))?\s*/\s*(?P<b>\d{1,3}(?:[ \u00A0]\d{3})*|\d+)(?:,(?P<bk>\d{1,2}))?")


class _ParsedMoney(NamedTuple):
    value: float
    start: int
    end: int


def _norm(s: str) -> str:
    s2 = s.strip().lower()
    s2 = re.sub(r"\\s+", " ", s2)
    return s2


def _money_to_float(m: re.Match[str]) -> float:
    rub_raw = m.group("rub").replace(" ", "").replace("\u00A0", "")
    kop_raw = m.group("kop").ljust(2, "0")
    return float(f"{int(rub_raw)}.{kop_raw}")


def _extract_all_money(line: str) -> list[_ParsedMoney]:
    out: list[_ParsedMoney] = []
    for m in _MONEY_RE.finditer(line):
        out.append(_ParsedMoney(value=_money_to_float(m), start=m.start(), end=m.end()))
    return out


def _slugify(s: str) -> str:
    t = re.sub(r"[^a-zA-Z0-9а-яА-Я]+", "_", s.strip()).strip("_").lower()
    return t[:80] if t else "item"


def _make_aliases(name: str) -> list[str]:
    """
    Minimal alias generator to catch common user variants and typos.
    This is intentionally conservative: it must not hallucinate services.
    """
    base = _norm(name)
    variants = {base}
    variants.add(re.sub(r"[().,–—-]+", " ", base))
    variants.add(re.sub(r"\\s+", " ", re.sub(r"[^a-zа-я0-9 ]+", " ", base)))
    out = [v.strip() for v in variants if v.strip()]
    return sorted(set(out))


def _extract_lines_from_pdf(pdf_path: Path) -> Iterable[str]:
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            for line in text.splitlines():
                ln = line.strip()
                if ln:
                    yield ln


def build_price_list_from_pdf(pdf_path: Path) -> PriceList:
    """
    Best-effort extractor for the provided `ПРЕЙСКУРАНТ на 2026 год.pdf`.

    Why best-effort:
    - PDF tables are often not semantically tagged.
    - We still need a robust fallback that doesn't crash the bot.

    Strategy:
    - Recognize section headers (\"1.\", \"2.\", ...), use them as categories.
    - Recognize money patterns, treat the preceding text as a service name.
    - Mark % rules explicitly when encountered (\"3% от сметной стоимости\").
    """
    categories: list[PriceCategory] = []
    current: PriceCategory | None = None

    # PDF rows are often broken across multiple lines; we accumulate name fragments
    # until we see at least one money token.
    pending_name_parts: list[str] = []

    def flush_pending_as_service(line: str, monies: list[_ParsedMoney]) -> None:
        nonlocal pending_name_parts, current
        if current is None or not monies:
            pending_name_parts = []
            return

        # Service name = pending fragments + text before first money in current line
        prefix = line[: monies[0].start].strip(" .-—–")
        name = " ".join([*pending_name_parts, prefix]).strip()
        pending_name_parts = []

        if not name or len(name) < 3:
            return

        # Handle special pricing rules:
        low = line.lower()
        if "3% от сметной стоимости" in low:
            svc_id = _slugify(f"{current.id}_{name}")
            current.services.append(
                PriceService(
                    id=svc_id,
                    name=name,
                    unit="шт",
                    price_without_vat=None,
                    pricing_rule="percent_of_subtotal:0.03",
                    aliases=_make_aliases(name),
                )
            )
            return

        # Range prices like "800 – 1200*"
        rng = _RANGE_RE.search(line)
        if rng:
            a = float(rng.group("a").replace(" ", "").replace("\u00A0", ""))
            b = float(rng.group("b").replace(" ", "").replace("\u00A0", ""))
            svc_id = _slugify(f"{current.id}_{name}")
            current.services.append(
                PriceService(
                    id=svc_id,
                    name=name,
                    unit=None,
                    price_without_vat=None,
                    pricing_rule=f"range:{a}-{b}",
                    aliases=_make_aliases(name),
                )
            )
            return

        # Slash variant like "640 / 740 32 / 37" -> store as rule, not two separate services
        if "/" in line and len(monies) >= 1:
            svc_id = _slugify(f"{current.id}_{name}")
            current.services.append(
                PriceService(
                    id=svc_id,
                    name=name,
                    unit=None,
                    price_without_vat=monies[0].value,
                    vat_rate=0.05,
                    pricing_rule="see_price_variants",
                    aliases=_make_aliases(name),
                )
            )
            return

        price_wo_vat = monies[0].value
        svc_id = _slugify(f"{current.id}_{name}")
        current.services.append(
            PriceService(
                id=svc_id,
                name=name,
                unit=None,
                price_without_vat=price_wo_vat,
                vat_rate=0.05,
                aliases=_make_aliases(name),
            )
        )

    for line in _extract_lines_from_pdf(pdf_path):
        # Category headers: "1. ..." / "2. ..."
        if re.match(r"^\d+\.", line) and len(line) < 180:
            current = PriceCategory(id=_slugify(line), name=line, services=[])
            categories.append(current)
            pending_name_parts = []
            continue

        if current is None:
            continue

        monies = _extract_all_money(line)
        if monies:
            flush_pending_as_service(line, monies)
            continue

        # Not a money row: treat as part of the next service name, but skip obvious headers.
        low = line.lower()
        if any(
            k in low
            for k in [
                "наименование услуги",
                "стоимость",
                "кроме того",
                "единица",
                "объект",
                "метод",
                "примечание",
                "--",
            ]
        ):
            continue

        pending_name_parts.append(line.strip())

    return PriceList(year=2026, vat_rate=0.05, categories=categories)


def rebuild_price_json_from_pdf(*, pdf_path: Path, json_path: Path) -> dict[str, Any]:
    """
    Build from PDF and overwrite JSON with a normalized structure.
    Returns a small report.
    """
    price_list = build_price_list_from_pdf(pdf_path)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(price_list.model_dump(mode="json"), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    services_count = sum(len(c.services) for c in price_list.categories)
    empty_cats = [c.name for c in price_list.categories if not c.services]

    return {
        "categories": len(price_list.categories),
        "services": services_count,
        "empty_categories": empty_cats[:20],
    }


def build_price_list_from_docx(docx_path: Path) -> PriceList:
    """
    Extract price list from DOCX using python-docx.

    This is the preferred path when available because it typically preserves
    Russian text better than PDF text extraction.
    """
    from docx import Document  # local import

    doc = Document(str(docx_path))

    categories: list[PriceCategory] = []
    current: PriceCategory | None = None

    def ensure_category(name: str) -> PriceCategory:
        nonlocal categories, current
        cat = PriceCategory(id=_slugify(name), name=name.strip(), services=[])
        categories.append(cat)
        current = cat
        return cat

    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.replace("\n", " ").strip() for c in row.cells]
            if not any(cells):
                continue

            # Skip header-like rows.
            low_join = " ".join(cells).lower()
            if any(
                k in low_join
                for k in [
                    "наименование",
                    "единица",
                    "стоимость",
                    "кроме того",
                    "ндс",
                    "1 2 3 4",
                ]
            ):
                continue

            # Heuristics for this document:
            # - col0 often contains a section number or object label
            # - col1 contains method/service name
            # - col2 contains price without VAT (or range)
            # - col3 contains VAT 5% amount
            c0 = cells[0] if len(cells) > 0 else ""
            c1 = cells[1] if len(cells) > 1 else ""
            c2 = cells[2] if len(cells) > 2 else ""

            # Category row: begins with "1." / "2." etc and has no clear price.
            if re.match(r"^\d+\.", c0) and not _MONEY_RE.search(c2) and "3%" not in low_join:
                ensure_category(c0)
                continue

            # Some categories are in c0 but without dots (e.g. "Вода ...")
            if c0 and not _MONEY_RE.search(c2) and len(c0) < 80 and len(c1) == 0:
                ensure_category(c0)
                continue

            if current is None:
                # Fallback bucket
                current = ensure_category("Прейскурант 2026")

            # 3% pricing rule rows
            if "3% от сметной стоимости" in low_join:
                name = (c1 or c0).strip() or "Оформление протокола (3% от сметной стоимости)"
                current.services.append(
                    PriceService(
                        id=_slugify(f"{current.id}_{name}"),
                        name=name,
                        unit="шт",
                        price_without_vat=None,
                        vat_rate=0.05,
                        pricing_rule="percent_of_subtotal:0.03",
                        aliases=_make_aliases(name),
                    )
                )
                continue

            monies = _extract_all_money(c2)
            if not monies:
                # Range like "800 – 1200*"
                rng = _RANGE_RE.search(c2)
                if rng and (c1 or c0):
                    name = (c1 or c0).strip()
                    a = float(rng.group("a").replace(" ", "").replace("\u00A0", ""))
                    b = float(rng.group("b").replace(" ", "").replace("\u00A0", ""))
                    current.services.append(
                        PriceService(
                            id=_slugify(f"{current.id}_{name}"),
                            name=name,
                            unit=None,
                            price_without_vat=None,
                            vat_rate=0.05,
                            pricing_rule=f"range:{a}-{b}",
                            aliases=_make_aliases(name),
                        )
                    )
                continue

            name = (c1 or c0).strip()
            if not name or len(name) < 2:
                continue

            current.services.append(
                PriceService(
                    id=_slugify(f"{current.id}_{name}"),
                    name=name,
                    unit=None,
                    price_without_vat=monies[0].value,
                    vat_rate=0.05,
                    pricing_rule=None,
                    aliases=_make_aliases(name),
                )
            )

    return PriceList(year=2026, vat_rate=0.05, categories=categories)


def rebuild_price_json_from_docx(*, docx_path: Path, json_path: Path) -> dict[str, Any]:
    price_list = build_price_list_from_docx(docx_path)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(price_list.model_dump(mode="json"), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    services_count = sum(len(c.services) for c in price_list.categories)
    empty_cats = [c.name for c in price_list.categories if not c.services]
    return {
        "categories": len(price_list.categories),
        "services": services_count,
        "empty_categories": empty_cats[:20],
    }


def load_price_list(data_path: Path, fallback_pdf_path: Path | None = None) -> PriceList:
    """
    Load structured JSON first; if it's empty/invalid and a PDF is available,
    build it from PDF and persist JSON to `data_path`.
    """
    try:
        raw = json.loads(data_path.read_text(encoding="utf-8"))
        price_list = PriceList.model_validate(raw)
        if price_list.categories:
            return price_list
    except Exception:
        price_list = None

    # Prefer DOCX source if present рядом с проектом.
    docx_path = data_path.resolve().parents[2] / "ПРЕЙСКУРАНТ на 2026 год.docx"
    if docx_path.exists():
        built = build_price_list_from_docx(docx_path)
        data_path.write_text(
            json.dumps(built.model_dump(mode="json"), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return built

    if fallback_pdf_path and fallback_pdf_path.exists():
        built = build_price_list_from_pdf(fallback_pdf_path)
        data_path.write_text(
            json.dumps(built.model_dump(mode="json"), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return built

    # Last-resort empty list to keep the bot operational.
    return PriceList(year=2026, vat_rate=0.05, categories=[])


@dataclass(frozen=True)
class ServiceIndex:
    by_id: dict[str, PriceService]
    by_alias: dict[str, str]  # alias -> service_id


def build_index(price_list: PriceList) -> ServiceIndex:
    by_id: dict[str, PriceService] = {}
    by_alias: dict[str, str] = {}

    for cat in price_list.categories:
        for svc in cat.services:
            by_id[svc.id] = svc
            for a in svc.aliases:
                by_alias.setdefault(_norm(a), svc.id)
            by_alias.setdefault(_norm(svc.name), svc.id)

    return ServiceIndex(by_id=by_id, by_alias=by_alias)

