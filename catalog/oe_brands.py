"""Shared suggestions for the OE editor. Keep supplier labels as reported."""
from pathlib import Path
from catalog import compact, normalize
from specialists import brand_family


DEFAULTS = (
    "ACURA", "ALFA ROMEO", "ASTON MARTIN", "AUDI", "BENTLEY", "BMW", "BUICK", "BYD",
    "CADILLAC", "CHEVROLET", "CHRYSLER", "CITROEN", "DACIA", "DODGE", "FIAT", "FORD",
    "GEELY", "GENERAL MOTORS", "GENESIS", "GM", "GMC", "HONDA", "HYUNDAI", "HYUNDAI/KIA",
    "INFINITI", "ISUZU", "IVECO",
    "JAGUAR", "JEEP", "KIA", "LAND ROVER", "LEXUS", "LINCOLN", "MASERATI", "MAZDA",
    "MERCEDES BENZ", "MINI", "MITSUBISHI", "NISSAN", "OPEL", "PEUGEOT", "PORSCHE",
    "RAM", "RENAULT", "ROLLS-ROYCE", "SEAT", "SKODA", "SUBARU", "SUZUKI", "TESLA",
    "TOYOTA", "VAG", "VOLKSWAGEN", "VOLVO", "ZEEKR",
)


FAMILY_LABELS = {compact(name): name for name in DEFAULTS}


def review_brand(name):
    """Use the catalogue family for GS proposals, retaining unknown makes."""
    return FAMILY_LABELS.get(brand_family(name), " ".join(name.upper().split()))


def register(db, name):
    name = " ".join(name.split())
    key = normalize(name)
    if not key:
        return ""
    db.execute("INSERT INTO oe_brand(search_key, name) VALUES (?, ?) ON CONFLICT DO NOTHING",
               (key, name))
    return db.execute("SELECT name FROM oe_brand WHERE search_key = ?", (key,)).fetchone()[0]


def initialize(db):
    view = db.execute("SELECT sql FROM sqlite_master WHERE name='catalog_claim'").fetchone()
    if view and "brand_edit" not in view[0]:
        schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        migration = schema[schema.index("CREATE TABLE IF NOT EXISTS brand_edit"):]
        db.executescript("BEGIN IMMEDIATE; DROP VIEW catalog_claim;\n" + migration + "\nCOMMIT;")
    db.execute("""CREATE TABLE IF NOT EXISTS oe_brand (
                    search_key TEXT PRIMARY KEY, name TEXT NOT NULL
                  )""")
    for name in DEFAULTS:
        register(db, name)
    for row in db.execute("SELECT DISTINCT brand FROM original_cross_reference WHERE length(brand) BETWEEN 1 AND 160"):
        register(db, row[0])


def choices(db):
    return [row[0] for row in db.execute("SELECT name FROM oe_brand ORDER BY search_key")]


def aftermarket_choices(db):
    return [row[0] for row in db.execute("""
        SELECT brand FROM aftermarket_cross_reference WHERE brand != ''
        UNION SELECT b.brand FROM brand_edit b JOIN claim c ON c.id=b.claim_id
        WHERE c.kind='aftermarket' ORDER BY 1 COLLATE NOCASE""")]
