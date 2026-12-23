"""Сравнение нормализованных карточек в единицах входного JSON, без SQL."""

from dataclasses import dataclass
from decimal import Decimal

from .models import AMOUNTS, MONTHS, RATES


@dataclass(frozen=True)
class Difference:
    field: str
    old_value: object
    new_value: object
    priority: int


def delta(old, new) -> float | None:
    if type(old) in (float, int) and type(new) in (float, int):
        return float(Decimal(str(new)) - Decimal(str(old)))
    return None


def priority(field: str, old, new) -> int:
    """3 — высокий приоритет, 2 — средний, 1 — низкий."""
    if field in RATES:
        shift = delta(old, new)
        return 3 if shift is None or abs(shift) >= 1 else 2
    if field == "currency":
        return 3
    if field in (*AMOUNTS, *MONTHS, "rate_conditions") or delta(old, new) is not None:
        return 2
    return 1


def compare(before: dict, after: dict, prefix: str = "") -> list[Difference]:
    """Вложенные объекты сравниваются по полям, списки целиком."""
    differences = []
    for key in sorted(before.keys() | after.keys()):
        field = prefix + key
        old, new = before.get(key), after.get(key)
        if isinstance(old, dict) and isinstance(new, dict):
            differences.extend(compare(old, new, field + "."))
        elif old != new or isinstance(old, bool) != isinstance(new, bool):
            differences.append(Difference(field, old, new, priority(field, old, new)))
    return differences
