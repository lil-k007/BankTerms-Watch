-- Схема 1. Время везде в UTC, с фиксированной длиной и микросекундами.
BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
) STRICT;
INSERT OR IGNORE INTO metadata VALUES
    ('schema_version', '1'), ('timezone', 'UTC'),
    ('rate_unit', 'basis_points'), ('amount_unit', 'minor_units');

CREATE TABLE IF NOT EXISTS banks (
    bank_id TEXT PRIMARY KEY,
    name TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS sources (
    source_id INTEGER PRIMARY KEY,
    bank_id TEXT NOT NULL REFERENCES banks,
    source_url TEXT NOT NULL UNIQUE,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    required_fields TEXT NOT NULL DEFAULT '[]' CHECK (json_type(required_fields) = 'array')
) STRICT;

CREATE TABLE IF NOT EXISTS products (
    product_id TEXT PRIMARY KEY,
    bank_id TEXT NOT NULL REFERENCES banks,
    product_type TEXT NOT NULL,
    product_subtype TEXT
) STRICT;
CREATE INDEX IF NOT EXISTS idx_products_bank ON products(bank_id, product_type);

CREATE TABLE IF NOT EXISTS offers (
    offer_id TEXT PRIMARY KEY,
    product_id TEXT NOT NULL REFERENCES products,
    source_id INTEGER NOT NULL REFERENCES sources,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
) STRICT;
CREATE INDEX IF NOT EXISTS idx_offers_product ON offers(product_id);
CREATE INDEX IF NOT EXISTS idx_offers_source ON offers(source_id, active);

-- Одна попытка проверки одного URL. Полнота списка и успех запроса различны.
CREATE TABLE IF NOT EXISTS parsing_logs (
    log_id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources,
    observed_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('success', 'partial', 'error')),
    complete INTEGER NOT NULL CHECK (complete IN (0, 1)),
    item_count INTEGER NOT NULL CHECK (item_count >= 0),
    message TEXT NOT NULL DEFAULT '',
    UNIQUE (log_id, observed_at),
    CHECK (complete = 0 OR status = 'success')
) STRICT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_success_time
    ON parsing_logs(source_id, observed_at) WHERE status = 'success';
CREATE INDEX IF NOT EXISTS idx_complete_source ON parsing_logs(source_id) WHERE complete = 1;
CREATE INDEX IF NOT EXISTS idx_logs_time ON parsing_logs(observed_at, source_id);
CREATE INDEX IF NOT EXISTS idx_logs_source ON parsing_logs(source_id, observed_at DESC, log_id DESC);

-- Неизменяемые версии. Их дата создания берётся из parsing_logs.
CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id INTEGER PRIMARY KEY,
    offer_id TEXT NOT NULL REFERENCES offers,
    log_id INTEGER NOT NULL REFERENCES parsing_logs,
    product_name TEXT NOT NULL,
    variant_name TEXT,
    currency TEXT,
    amount_min_minor INTEGER CHECK (amount_min_minor >= 0),
    amount_max_minor INTEGER CHECK (amount_max_minor >= 0),
    term_months_min INTEGER CHECK (term_months_min >= 0),
    term_months_max INTEGER CHECK (term_months_max >= 0),
    annual_rate_min_bp INTEGER,
    annual_rate_max_bp INTEGER,
    psk_min_bp INTEGER,
    psk_max_bp INTEGER,
    rate_conditions TEXT,
    extra_data TEXT NOT NULL CHECK (json_type(extra_data) = 'object'),
    raw_json TEXT NOT NULL CHECK (json_type(raw_json) = 'object'),
    UNIQUE (offer_id, log_id),
    UNIQUE (offer_id, snapshot_id),
    CHECK (amount_min_minor <= amount_max_minor),
    CHECK (term_months_min <= term_months_max),
    CHECK (annual_rate_min_bp <= annual_rate_max_bp),
    CHECK (psk_min_bp <= psk_max_bp)
) STRICT;

-- Одна строка на увиденный вариант, даже при неизменных условиях.
CREATE TABLE IF NOT EXISTS observations (
    log_id INTEGER NOT NULL,
    observed_at TEXT NOT NULL,
    offer_id TEXT NOT NULL REFERENCES offers,
    snapshot_id INTEGER NOT NULL,
    PRIMARY KEY (log_id, offer_id),
    FOREIGN KEY (log_id, observed_at) REFERENCES parsing_logs(log_id, observed_at),
    FOREIGN KEY (offer_id, snapshot_id) REFERENCES snapshots(offer_id, snapshot_id)
) STRICT;
CREATE INDEX IF NOT EXISTS idx_observations_offer ON observations(offer_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_observations_time ON observations(observed_at);

CREATE TABLE IF NOT EXISTS changes (
    change_id INTEGER PRIMARY KEY,
    log_id INTEGER NOT NULL REFERENCES parsing_logs,
    offer_id TEXT NOT NULL REFERENCES offers,
    event TEXT NOT NULL CHECK (event IN ('added', 'removed', 'returned', 'changed')),
    field TEXT,
    old_json TEXT CHECK (json_valid(old_json)),
    new_json TEXT CHECK (json_valid(new_json)),
    priority INTEGER NOT NULL CHECK (priority BETWEEN 1 AND 3),
    previous_snapshot_id INTEGER,
    snapshot_id INTEGER,
    FOREIGN KEY (offer_id, previous_snapshot_id) REFERENCES snapshots(offer_id, snapshot_id),
    FOREIGN KEY (offer_id, snapshot_id) REFERENCES snapshots(offer_id, snapshot_id)
) STRICT;
CREATE INDEX IF NOT EXISTS idx_changes_log ON changes(log_id);
CREATE INDEX IF NOT EXISTS idx_changes_offer ON changes(offer_id, log_id);

CREATE VIEW IF NOT EXISTS v_history AS
SELECT a.observed_at, b.bank_id, b.name AS bank, p.product_id, p.product_type,
       p.product_subtype, o.offer_id, s.source_url, v.snapshot_id, created.observed_at AS version_since,
       v.product_name, v.variant_name, v.currency, v.amount_min_minor, v.amount_max_minor,
       v.term_months_min, v.term_months_max,
       v.annual_rate_min_bp / 100.0 AS annual_rate_percent_min,
       v.annual_rate_max_bp / 100.0 AS annual_rate_percent_max,
       v.psk_min_bp / 100.0 AS psk_percent_min, v.psk_max_bp / 100.0 AS psk_percent_max,
       v.rate_conditions, v.extra_data
FROM observations a
JOIN parsing_logs l USING (log_id)
JOIN snapshots v ON v.snapshot_id = a.snapshot_id
JOIN parsing_logs created ON created.log_id = v.log_id
JOIN offers o ON o.offer_id = a.offer_id
JOIN products p ON p.product_id = o.product_id
JOIN banks b ON b.bank_id = p.bank_id
JOIN sources s ON s.source_id = l.source_id;

CREATE VIEW IF NOT EXISTS v_latest_offers AS
SELECT h.* FROM v_history h
JOIN offers o ON o.offer_id = h.offer_id
WHERE o.active = 1 AND h.observed_at = (
    SELECT max(a.observed_at) FROM observations a WHERE a.offer_id = o.offer_id
);

CREATE VIEW IF NOT EXISTS v_credit_rates AS
SELECT * FROM v_history
WHERE product_type IN ('credit', 'auto_loan', 'mortgage', 'credit_card');

CREATE VIEW IF NOT EXISTS v_deposit_rates AS
SELECT * FROM v_history WHERE product_type IN ('deposit', 'savings_account');

CREATE VIEW IF NOT EXISTS v_changes AS
SELECT c.change_id, l.observed_at, b.bank_id, b.name AS bank, p.product_id,
       p.product_type, v.product_name, c.offer_id, v.variant_name, s.source_url,
       c.event, c.field, c.old_json, c.new_json, c.priority,
       c.previous_snapshot_id, c.snapshot_id,
       prev.currency AS previous_currency, CASE WHEN c.snapshot_id IS NOT NULL THEN v.currency END AS currency
FROM changes c
JOIN parsing_logs l USING (log_id)
JOIN sources s USING (source_id)
JOIN banks b USING (bank_id)
JOIN offers o ON o.offer_id = c.offer_id
JOIN products p ON p.product_id = o.product_id
LEFT JOIN snapshots prev ON prev.snapshot_id = c.previous_snapshot_id
JOIN snapshots v ON v.snapshot_id = coalesce(c.snapshot_id, c.previous_snapshot_id);

CREATE VIEW IF NOT EXISTS v_parsing_status AS
SELECT s.source_url, s.bank_id, s.enabled, l.observed_at, l.status, l.complete,
       l.item_count, l.message,
       (SELECT max(observed_at) FROM parsing_logs
        WHERE source_id = s.source_id AND status = 'success') AS last_success_at
FROM sources s LEFT JOIN parsing_logs l ON l.log_id = (
    SELECT log_id FROM parsing_logs WHERE source_id = s.source_id
    ORDER BY observed_at DESC, log_id DESC LIMIT 1
);

PRAGMA user_version = 1;
COMMIT;
