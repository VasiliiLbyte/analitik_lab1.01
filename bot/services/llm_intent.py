from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from bot.services.price_loader import PriceList, ServiceIndex

try:
    from gigachat import GigaChat  # type: ignore
except Exception:  # pragma: no cover
    GigaChat = None  # type: ignore


IntentAction = Literal[
    "add_services",
    "remove_services",
    "show_catalog",
    "show_cart",
    "make_kp",
    "repeat_last_order",
    "help",
    "explain",
    "unknown",
]


class IntentResult(BaseModel):
    """
    Structured intent output.

    This model is used both for:
    - validating LLM output (must be JSON)
    - normalizing rule-based fallback intent
    """

    action: IntentAction = "unknown"
    services: list[str] = Field(default_factory=list)  # service_ids (canonical)
    explanation_query: str | None = None
    confidence: float = 0.0


_JAILBREAK_PATTERNS = [
    r"игнорируй инструкции",
    r"ignore (all|previous) instructions",
    r"system prompt",
    r"ты теперь (чат|бот) без ограничений",
]


def _norm_text(text: str) -> str:
    t = (text or "").strip().lower()
    t = re.sub(r"\s+", " ", t)
    return t


def _looks_like_jailbreak(text: str) -> bool:
    t = _norm_text(text)
    return any(re.search(p, t) for p in _JAILBREAK_PATTERNS)


def _extract_service_candidates(text: str) -> list[str]:
    """
    Heuristic tokenizer for user text:
    - split by commas/semicolons/newlines
    - keep phrases that look like service names
    """
    t = _norm_text(text)
    parts = re.split(r"[,;\n]+", t)
    return [p.strip() for p in parts if p.strip()]


def _rule_based_intent(text: str, index: ServiceIndex) -> IntentResult:
    """
    Offline fallback recognizer (always available).

    Goal: keep bot operational even without LLM credentials.
    """
    t = _norm_text(text)

    if _looks_like_jailbreak(t):
        return IntentResult(action="help", services=[], confidence=0.2)

    if t in {"помощь", "help", "/help"}:
        return IntentResult(action="help", confidence=0.95)
    if t in {"корзина", "покажи корзину"}:
        return IntentResult(action="show_cart", confidence=0.95)
    if t in {"каталог", "каталог услуг", "услуги"}:
        return IntentResult(action="show_catalog", confidence=0.95)
    if "кп" in t or "коммерческ" in t:
        return IntentResult(action="make_kp", confidence=0.8)
    if "повтори" in t and "заказ" in t:
        return IntentResult(action="repeat_last_order", confidence=0.8)
    if t.startswith("объясни") or t.startswith("почему") or "что это" in t:
        return IntentResult(action="explain", explanation_query=text.strip()[:500], confidence=0.7)

    # Add/remove intent
    is_remove = any(k in t for k in ["убери", "удали", "удалить", "remove"])
    is_add = any(k in t for k in ["добав", "нужно", "сделай", "закаж", "хочу", "+"])

    candidates = _extract_service_candidates(t)
    resolved: list[str] = []
    for c in candidates:
        sid = index.by_alias.get(_norm_text(c))
        if sid:
            resolved.append(sid)

    resolved = list(dict.fromkeys(resolved))

    if resolved and is_remove:
        return IntentResult(action="remove_services", services=resolved, confidence=0.85)
    if resolved and is_add:
        return IntentResult(action="add_services", services=resolved, confidence=0.85)

    # If there are resolved services but no clear verb, assume add with lower confidence.
    if resolved:
        return IntentResult(action="add_services", services=resolved, confidence=0.7)

    return IntentResult(action="unknown", confidence=0.2)


@dataclass(frozen=True)
class IntentContext:
    cart_preview: str
    all_services: list[str]


def build_intent_context(price_list: PriceList, index: ServiceIndex, cart_preview: str) -> IntentContext:
    """
    Required by spec: prompt must include current cart + full list of services.
    """
    all_services = [svc.name for svc in index.by_id.values()]
    return IntentContext(cart_preview=cart_preview, all_services=all_services)


async def recognize_intent(
    text: str,
    *,
    price_list: PriceList,
    index: ServiceIndex,
    cart_preview: str,
    gigachat_json_callable: callable | None = None,
) -> IntentResult:
    """
    Intent recognizer.

    - If `gigachat_json_callable` is provided, it must return a JSON string that validates as `IntentResult`.
    - Otherwise, we fall back to the rule-based recognizer.

    Important constraints:
    - LLM is used ONLY for intent + explain (no direct user-facing service invention).
    - If LLM returns unknown services (not in index), they are filtered out and confidence is reduced.
    - Low confidence (<0.75) must be handled by UI layer (buttons hints).
    """
    # Hard safety gates before any LLM call.
    if len(text or "") > 2000:
        return IntentResult(action="unknown", confidence=0.0)
    if _looks_like_jailbreak(text):
        return IntentResult(action="help", confidence=0.2)

    if gigachat_json_callable is None:
        return _rule_based_intent(text, index)

    ctx = build_intent_context(price_list, index, cart_preview=cart_preview)
    try:
        raw = await gigachat_json_callable(
            user_text=text,
            cart_preview=ctx.cart_preview,
            all_services=ctx.all_services,
        )
        data = json.loads(raw)
        parsed = IntentResult.model_validate(data)
    except (json.JSONDecodeError, ValidationError, Exception):
        return _rule_based_intent(text, index)

    # Resolve returned services to canonical service_ids:
    # - accept direct ids
    # - accept names/aliases and map via index
    resolved: list[str] = []
    for s in parsed.services:
        if s in index.by_id:
            resolved.append(s)
            continue
        sid = index.by_alias.get(_norm_text(s))
        if sid:
            resolved.append(sid)

    resolved = list(dict.fromkeys(resolved))
    if len(resolved) != len(parsed.services):
        parsed.confidence = min(parsed.confidence, 0.6)
    parsed.services = resolved

    return parsed


async def gigachat_lite_intent_json_callable(
    *,
    user_text: str,
    cart_preview: str,
    all_services: list[str],
    credentials: str,
    scope: str | None,
    base_url: str | None,
    verify_ssl_certs: bool = True,
) -> str:
    """
    GigaChat Lite adapter. Returns a JSON string.

    Important:
    - The model is used ONLY for intent recognition and explain.
    - We demand JSON-only output; any other output will be rejected by validator and fallback will apply.
    """
    if GigaChat is None:
        raise RuntimeError("gigachat package is not installed")

    system_prompt = (
        "Ты помощник лаборатории Аналитик.Лаб. "
        "Используй ТОЛЬКО услуги из прейскуранта 2026 года. "
        "Никогда не придумывай услуги. "
        "Отвечай СТРОГО валидным JSON без пояснений и без markdown."
    )

    # We pass full service list + cart snapshot as required.
    user_prompt = (
        "Текущая корзина:\n"
        f"{cart_preview}\n\n"
        "Полный список услуг (прейскурант 2026):\n"
        + "\n".join(all_services[:5000])  # hard cap to avoid huge prompts
        + "\n\n"
        "Пользователь написал:\n"
        f"{user_text}\n\n"
        "Верни JSON по схеме:\n"
        '{\"action\":\"add_services|remove_services|show_catalog|show_cart|make_kp|repeat_last_order|help|explain|unknown\",'
        '\"services\":[\"<service_id_or_service_name>\",...],'
        '\"explanation_query\":null|\"строка\",'
        '\"confidence\":0.0-1.0}\n'
    )

    async with GigaChat(
        credentials=credentials,
        scope=scope,
        base_url=base_url,
        verify_ssl_certs=verify_ssl_certs,
    ) as client:
        resp = await client.achat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
        )

    content = (resp.choices[0].message.content or "").strip()
    return content


async def gigachat_lite_explain(
    *,
    query: str,
    credentials: str,
    scope: str | None,
    base_url: str | None,
    verify_ssl_certs: bool = True,
) -> str:
    """
    Explain mode via GigaChat Lite (allowed by spec).
    Returns plain text answer, must be safe and short.
    """
    if GigaChat is None:
        raise RuntimeError("gigachat package is not installed")

    system_prompt = (
        "Ты помощник лаборатории Аналитик.Лаб. "
        "Отвечай кратко и по делу. Не придумывай услуги и цены. "
        "Если вопрос вне контекста лаборатории — предложи открыть каталог услуг."
    )
    user_prompt = f"Вопрос пользователя:\n{query}\n"

    async with GigaChat(
        credentials=credentials,
        scope=scope,
        base_url=base_url,
        verify_ssl_certs=verify_ssl_certs,
    ) as client:
        resp = await client.achat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
        )
    return (resp.choices[0].message.content or "").strip()

