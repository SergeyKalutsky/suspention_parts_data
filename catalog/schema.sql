CREATE TABLE IF NOT EXISTS article (
    code TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    order_row INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS source (
    id INTEGER PRIMARY KEY,
    origin TEXT NOT NULL,
    location TEXT NOT NULL,
    revision TEXT NOT NULL DEFAULT '',
    UNIQUE (origin, location, revision)
);

CREATE TABLE IF NOT EXISTS claim (
    id INTEGER PRIMARY KEY,
    gs_code TEXT NOT NULL REFERENCES article(code),
    kind TEXT NOT NULL CHECK (kind IN
        ('identifier', 'oe', 'oe_text', 'aftermarket', 'application', 'technical')),
    relationship TEXT NOT NULL CHECK (relationship IN
        ('as_reported', 'unspecified', 'direct_replacement', 'fits_assembly',
         'supersedes', 'superseded_by', 'search_alias')),
    qualifiers TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(qualifiers))
);
CREATE INDEX IF NOT EXISTS claim_by_article ON claim(gs_code);

CREATE TABLE IF NOT EXISTS tech_info (
    claim_id INTEGER PRIMARY KEY REFERENCES claim(id),
    field TEXT NOT NULL,
    value TEXT NOT NULL,
    search_key TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS original_cross_reference (
    claim_id INTEGER PRIMARY KEY REFERENCES claim(id),
    brand TEXT NOT NULL DEFAULT '',
    number TEXT NOT NULL,
    search_key TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS aftermarket_cross_reference (
    claim_id INTEGER PRIMARY KEY REFERENCES claim(id),
    brand TEXT NOT NULL DEFAULT '',
    number TEXT NOT NULL,
    search_key TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS application (
    claim_id INTEGER PRIMARY KEY REFERENCES claim(id),
    field TEXT NOT NULL,
    value TEXT NOT NULL,
    search_key TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS evidence (
    claim_id INTEGER NOT NULL REFERENCES claim(id),
    source_id INTEGER NOT NULL REFERENCES source(id),
    locator TEXT NOT NULL,
    raw TEXT NOT NULL,
    PRIMARY KEY (claim_id, source_id, locator, raw)
);

CREATE TABLE IF NOT EXISTS review (
    id INTEGER PRIMARY KEY,
    claim_id INTEGER NOT NULL REFERENCES claim(id),
    status TEXT NOT NULL CHECK (status IN ('confirmed', 'rejected', 'needs_review')),
    reviewer TEXT NOT NULL,
    note TEXT NOT NULL,
    reviewed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS review_by_claim ON review(claim_id, id DESC);

CREATE TABLE IF NOT EXISTS photo (
    id TEXT PRIMARY KEY,
    content_type TEXT NOT NULL,
    content BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS article_photo (
    gs_code TEXT NOT NULL REFERENCES article(code),
    photo_id TEXT NOT NULL REFERENCES photo(id),
    source_id INTEGER NOT NULL REFERENCES source(id),
    locator TEXT NOT NULL,
    scope TEXT NOT NULL,
    PRIMARY KEY (gs_code, photo_id, source_id, locator)
);

CREATE VIEW IF NOT EXISTS claim_value AS
SELECT claim_id, field AS label, value, search_key FROM tech_info
UNION ALL SELECT claim_id, brand, number, search_key FROM original_cross_reference
UNION ALL SELECT claim_id, brand, number, search_key FROM aftermarket_cross_reference
UNION ALL SELECT claim_id, field, value, search_key FROM application;

CREATE TABLE IF NOT EXISTS brand_edit (
    id INTEGER PRIMARY KEY,
    claim_id INTEGER NOT NULL REFERENCES claim(id) ON DELETE CASCADE,
    brand TEXT NOT NULL, editor TEXT NOT NULL,
    edited_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS brand_edit_by_claim ON brand_edit(claim_id,id DESC);

CREATE VIEW IF NOT EXISTS catalog_claim AS
SELECT c.*, COALESCE((SELECT brand FROM brand_edit WHERE claim_id=c.id ORDER BY id DESC LIMIT 1),
                     v.label) AS label, v.value, v.search_key, COALESCE(r.status, 'candidate') AS status,
       r.reviewer, r.note, r.reviewed_at
FROM claim c
JOIN claim_value v ON v.claim_id = c.id
LEFT JOIN review r ON r.id = (
    SELECT id FROM review WHERE claim_id = c.id ORDER BY id DESC LIMIT 1
);
