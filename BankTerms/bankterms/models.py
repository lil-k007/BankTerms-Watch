"""Проверка ответа парсера и перевод в единицы хранения."""

import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urlsplit


class ValidationError(ValueError):
    """Карточку нельзя считать достоверным наблюдением."""


@dataclass(frozen=True)
class Card:
    product_id: str
    product_type: str
    product_subtype: str | None
    offer_id: str
    terms: dict
    raw_json: str


@dataclass(frozen=True)
class CheckResult:
    log_id: int
    status: str
    observations: int = 0
    versions: int = 0
    changes: int = 0
    replayed: bool = False


RATES = {
    "annual_rate_percent_min": "annual_rate_min_bp",
    "annual_rate_percent_max": "annual_rate_max_bp",
    "psk_percent_min": "psk_min_bp",
    "psk_percent_max": "psk_max_bp",
}
AMOUNTS = ("amount_min", "amount_max")
MONTHS = ("term_months_min", "term_months_max")
TEXT = ("product_name", "variant_name", "rate_conditions")
# Число десятичных знаков в минимальной денежной единице.
CURRENCY_DIGITS = {
    "RUB": 2,
    "USD": 2,
    "EUR": 2,
    "CNY": 2,
    "BYN": 2,
    "KZT": 2,
    "GBP": 2,
    "CHF": 2,
    "AED": 2,
    "TRY": 2,
    "JPY": 0,
    "KWD": 3,
}
IDENTITY = {
    "schema_version",
    "bank",
    "bank_id",
    "source_url",
    "observed_at",
    "product_id",
    "product_type",
    "product_subtype",
    "offer_id",
}
FIELDS = {*TEXT, *AMOUNTS, *MONTHS, *RATES, "currency", "extra_data"}


def dumps(value) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise ValidationError("Значение не представимо в JSON") from exc


def clean(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field}: нужна непустая строка")
    return " ".join(value.split())


def identifier(value, field: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]*", value):
        raise ValidationError(f"{field}: нужен стабильный идентификатор без пробелов")
    return value


def validate_url(url: str) -> None:
    if not isinstance(url, str) or any(c.isspace() for c in url):
        raise ValidationError("Некорректный source_url")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        raise ValidationError("Нужен HTTP(S) URL без логина и пароля")


def utc(value: str | datetime, *, allow_date: bool = False) -> str:
    """У границ запросов допустима дата без времени. У наблюдений обязателен пояс."""
    if isinstance(value, str):
        if allow_date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            value += "T00:00:00+00:00"
        try:
            if value.endswith("Z"):
                value = value[:-1] + "+00:00"
            value = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValidationError("Ожидается время ISO 8601") from exc
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValidationError("Нужны дата, время и часовой пояс")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def scaled(value, field: str, digits: int = 0) -> int | None:
    if value is None:
        return None
    if type(value) not in (int, float):
        raise ValidationError(f"{field}: ожидается число или null")
    number = Decimal(str(value))
    if not number.is_finite() or abs(number) > 10**15:
        raise ValidationError(f"{field}: значение вне диапазона")
    units = number * (10**digits)
    if units != units.to_integral_value() or abs(units) > 10**15:
        raise ValidationError(f"{field}: проверьте точность или диапазон")
    if field not in RATES and units < 0:
        raise ValidationError(f"{field}: отрицательная сумма или срок")
    return int(units)


def normalize_extra(value):
    if isinstance(value, dict):
        if any(not isinstance(k, str) or not k.strip() or "." in k for k in value):
            raise ValidationError("Ключ extra_data должен быть непустой строкой без точек")
        return {k: normalize_extra(v) for k, v in value.items()}
    if isinstance(value, list):
        return [normalize_extra(v) for v in value]
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, float) and not math.isfinite(value):
        raise ValidationError("В extra_data найдено неконечное число")
    return value


def has_value(value) -> bool:
    """Ноль и False содержательны, пустые коллекции или пробелы — нет."""
    if isinstance(value, dict):
        return any(has_value(item) for item in value.values())
    if isinstance(value, list):
        return any(has_value(item) for item in value)
    if isinstance(value, str):
        return bool(value.strip())
    return value is not None


def parse_card(data: dict, source, timestamp: str) -> Card:
    if not isinstance(data, dict):
        raise ValidationError("Карточка должна быть объектом JSON")
    unknown = set(data) - FIELDS - IDENTITY
    if unknown:
        raise ValidationError(f"Дополнительные поля перенесите в extra_data: {sorted(unknown)}")
    if data.get("schema_version", "1.0") != "1.0":
        raise ValidationError("Поддерживается формат карточки 1.0")
    if "observed_at" in data and utc(data["observed_at"]) != timestamp:
        raise ValidationError("Разное время у карточки и проверки")
    for field in ("bank_id", "source_url"):
        if data.get(field, source[field]) != source[field]:
            raise ValidationError(f"{field} не соответствует источнику")
    if "bank" in data and clean(data["bank"], "bank") != source["name"]:
        raise ValidationError("Банк не соответствует источнику")

    product = identifier(data.get("product_id"), "product_id")
    kind = identifier(data.get("product_type"), "product_type")
    subtype = data.get("product_subtype")
    if subtype is not None:
        identifier(subtype, "product_subtype")
    offer = identifier(data.get("offer_id", product + ":default"), "offer_id")
    terms = {k: clean(data[k], k) if data.get(k) is not None else None for k in TEXT}
    if not terms["product_name"]:
        raise ValidationError("Укажите product_name")
    currency = data.get("currency")
    if currency is not None:
        currency = clean(currency, "currency").upper()
        if currency not in CURRENCY_DIGITS:
            raise ValidationError(f"Добавьте валюту {currency} в CURRENCY_DIGITS")
    if not currency and any(data.get(k) is not None for k in AMOUNTS):
        raise ValidationError("Для суммы нужна валюта")
    terms["currency"] = currency
    for field in AMOUNTS:
        terms[field + "_minor"] = scaled(data.get(field), field, CURRENCY_DIGITS.get(currency, 0))
    for field in MONTHS:
        terms[field] = scaled(data.get(field), field)
    for field, column in RATES.items():
        terms[column] = scaled(data.get(field), field, 2)
    for low, high in (
        AMOUNTS,
        MONTHS,
        ("annual_rate_percent_min", "annual_rate_percent_max"),
        ("psk_percent_min", "psk_percent_max"),
    ):
        if data.get(low) is not None and data.get(high) is not None and data[low] > data[high]:
            raise ValidationError(f"{low} больше {high}")
    extra = data.get("extra_data", {})
    if not isinstance(extra, dict):
        raise ValidationError("extra_data должен быть объектом")
    terms["extra_data"] = dumps(normalize_extra(extra))
    indicators = {*RATES, *AMOUNTS, *MONTHS, "rate_conditions"}
    if not has_value(extra) and not any(data.get(k) is not None for k in indicators):
        raise ValidationError("Не найдено ни одного условия продукта")
    for path in json.loads(source["required_fields"]):
        value = data
        for key in path.split("."):
            value = value.get(key) if isinstance(value, dict) else None
        if not has_value(value):
            raise ValidationError(f"Не найден обязательный параметр {path}")
    return Card(product, kind, subtype, offer, terms, dumps(data))


def public_terms(row) -> dict:
    """Преобразовать строку snapshots или v_history в единицы входного JSON."""
    row = dict(row)
    result = {k: row[k] for k in (*TEXT, *MONTHS, "currency")}
    result["extra_data"] = json.loads(row["extra_data"])
    divisor = 10 ** CURRENCY_DIGITS.get(row["currency"], 0)
    for key in AMOUNTS:
        amount = row[key + "_minor"]
        result[key] = amount / divisor if amount is not None else None
    for key, column in RATES.items():
        if column in row:
            result[key] = row[column] / 100 if row[column] is not None else None
        else:
            result[key] = row[key]
    return result
