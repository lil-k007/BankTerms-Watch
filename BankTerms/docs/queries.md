# Запросы для панели, аналитики и дайджеста

[Главная](../README.md) · [Формат парсера](parser.md) · [Схема базы](storage.md)

Перед примерами выполните `python -m examples.demo` из корня проекта. Все примеры ниже читают учебный файл.

## История ставок и ПСК за декабрь

```python
from bankterms import Database

with Database("data/demo.db") as db:
    rows = db.get_rate_history(
        product_id="vtb_credit_cash",
        date_from="2026-12-01",
        date_to="2027-01-01",
    )
    for row in rows:
        print(row["observed_at"], row["annual_rate_percent_min"], row["psk_percent_min"])
```

Начало интервала включается, конец исключается. Дата без времени означает полночь UTC. Для всего декабря указывайте 1 января следующего года как конец. При передаче времени укажите часовой пояс. Для отдельного варианта добавьте `offer_id="vtb_credit_cash:default"`.

Если нужны все кредиты, включая ипотеку, автокредиты и кредитные карты, используйте SQL-представление `v_credit_rates`. В примере оставлены только наблюдения с известной границей годовой ставки.

```sql
SELECT bank, product_name, offer_id, observed_at,
       annual_rate_percent_min, annual_rate_percent_max,
       psk_percent_min, psk_percent_max
FROM v_credit_rates
WHERE observed_at >= '2026-12-01' AND observed_at < '2027-01-01'
  AND (annual_rate_percent_min IS NOT NULL OR annual_rate_percent_max IS NOT NULL)
ORDER BY observed_at, offer_id;
```

## Изменения за неделю

```python
from bankterms import Database
from bankterms.export import export_changes

with Database("data/demo.db") as db:
    changes = db.get_changes(date_from="2026-12-17", date_to="2026-12-24")
    export_changes(changes, "data/week.csv")
    for item in changes:
        print(item["bank"], item["event"], item["field"], item["old_value"], item["new_value"])
```

В рабочем приложении `db.get_changes(days=7)` выбирает последние семь суток от текущего времени UTC. Для повторяемого календарного отчёта лучше задавать точные границы. Список упорядочен по убыванию приоритета, затем по времени от новых событий к старым.

Каждая запись содержит банк, продукт, вариант, URL, время, событие, параметр, значения до и после, разницу, приоритет и ссылки на версии. Один продукт может иметь несколько изменившихся полей. Для дайджеста их удобно группировать по `bank_id`, `offer_id` и `observed_at`. Для жизненного цикла предложения ориентируйтесь на `event`. Поле `field` в этом случае пустое.

При генерации резюме различайте годовую ставку и ПСК, указывайте вариант и ссылку на источник. Не считайте неизменной ставку, которую не удалось извлечь. Если в журнале нет успешной свежей проверки, сообщите о давности данных.

## Справочник методов

| Метод | Результат |
|---|---|
| `db.get_sources()` | Включённые URL, коды банков и правила проверки |
| `db.get_parsing_status()` | Последний статус каждого URL и время последнего успеха |
| `db.get_logs(source_url=None)` | Проверки с сообщениями об ошибках |
| `db.get_latest_products()` | Последние известные карточки активных вариантов |
| `db.get_history()` | Карточки по всем подтверждённым наблюдениям |
| `db.get_rate_history()` | Наблюдения, у которых известна хотя бы одна граница ставки или ПСК |
| `db.get_changes(min_priority=2)` | События с приоритетом 2 или 3 |
| `db.get_snapshot(1)` | Содержимое версии и исходная карточка |
| `db.compare_versions(1, 2)` | Отличия двух версий одного варианта, включая несоседние |

Для последних карточек, истории, ставок и изменений доступны фильтры `bank_id`, `product_type`, `product_id` и `offer_id`. Для истории, ставок и изменений также действуют `date_from` и `date_to`. Тип продукта фильтруется по точному коду.

## Те же операции из терминала

```bash
python -m bankterms --db data/demo.db status
python -m bankterms --db data/demo.db logs
python -m bankterms --db data/demo.db latest --product-type debit_card
python -m bankterms --db data/demo.db history --bank-id vtb
python -m bankterms --db data/demo.db rates --product-id vtb_credit_cash --from 2026-12-01 --to 2027-01-01
python -m bankterms --db data/demo.db compare 1 2
python -m bankterms --db data/demo.db changes --from 2026-12-17 --to 2026-12-24 --csv data/week.csv
```

Для импорта одной карточки в отдельную учебную базу выполните следующие команды.

```bash
python -m bankterms --db import.db init --sources examples/sources.json
python -m bankterms --db import.db ingest examples/vtb.json
```

Для загрузки списка добавьте URL в белый список и используйте JSON с полями `source_url`, `observed_at` и массивом `items`, как в [catalog.json](../examples/catalog.json). Флаг `--complete` разрешает помечать отсутствующие варианты исчезнувшими. Флаги `--confirm-empty` и `--allow-missing` соответствуют параметрам [record_check](parser.md).

CSV записывается в UTF-8 с BOM, с разделителем «точка с запятой» и десятичной запятой. В Excel при необходимости выберите импорт из текста с этими параметрами. Файл отчёта с указанным именем перезаписывается.
