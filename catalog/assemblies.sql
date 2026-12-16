CREATE TABLE IF NOT EXISTS assembly_pair (
    parent TEXT NOT NULL REFERENCES article(code),
    child TEXT NOT NULL REFERENCES article(code),
    facts TEXT NOT NULL CHECK(json_valid(facts)),
    active INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(parent,child),
    CHECK((substr(parent,1,3)='ASC' AND substr(child,1,3)='AVB')
       OR (substr(parent,1,3)='SHS' AND substr(child,1,3)='SHA'))
);
CREATE TABLE IF NOT EXISTS assembly_review (
    id INTEGER PRIMARY KEY,
    parent TEXT NOT NULL,
    child TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('confirmed','pending','rejected')),
    numbers TEXT NOT NULL CHECK(json_valid(numbers)),
    reviewer TEXT NOT NULL,
    note TEXT NOT NULL,
    reviewed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(parent,child) REFERENCES assembly_pair(parent,child)
);
CREATE INDEX IF NOT EXISTS assembly_decisions ON assembly_review(parent,child,id DESC);
