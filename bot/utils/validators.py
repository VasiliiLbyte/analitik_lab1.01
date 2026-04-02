from __future__ import annotations

import re


def normalize_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


def is_cancel(text: str) -> bool:
    t = normalize_text(text).lower()
    return t in {"отмена", "cancel", "/cancel"}


def is_back(text: str) -> bool:
    t = normalize_text(text).lower()
    return t in {"назад", "back"}


def validate_inn(inn: str) -> bool:
    """
    Basic INN validation:
    - 10 digits for юридическое лицо
    - 12 digits for физическое лицо
    Full checksum can be added later; this already blocks obvious garbage.
    """
    digits = re.sub(r"\D", "", inn or "")
    if len(digits) not in {10, 12}:
        return False

    nums = [int(x) for x in digits]

    def _checksum(coeffs: list[int], n: list[int]) -> int:
        s = sum(c * d for c, d in zip(coeffs, n))
        return (s % 11) % 10

    if len(nums) == 10:
        c10 = [2, 4, 10, 3, 5, 9, 4, 6, 8]
        return _checksum(c10, nums[:9]) == nums[9]

    # 12 digits: two checksums
    c11 = [7, 2, 4, 10, 3, 5, 9, 4, 6, 8]
    c12 = [3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8]
    return _checksum(c11, nums[:10]) == nums[10] and _checksum(c12, nums[:11]) == nums[11]


def validate_kpp(kpp: str) -> bool:
    digits = re.sub(r"\D", "", kpp or "")
    return len(digits) == 9

