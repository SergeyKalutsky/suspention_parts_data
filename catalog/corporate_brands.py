"""Corporate upload names, separate from supplier labels and GS matching."""
from collections import defaultdict
from functools import lru_cache

from catalog import SOURCE_DIR, compact, normalize, tidy, workbook_rows, workbook_source
from specialists import brand_family


WORKBOOK = SOURCE_DIR / "Брендс.xlsx"


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS corporate_brand (
        name TEXT PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES source(id),
        locator TEXT NOT NULL
    )""")


def import_brands(db, path=WORKBOOK):
    """Replace the current dictionary inside the caller's transaction."""
    names = {}
    with workbook_rows(path) as (sheet, rows):
        header = next(rows, ())
        if not header or tidy(header[0]) != "Наименование":
            raise ValueError(f"Expected Наименование in {path.name} / {sheet}!A1")
        for index, row in enumerate(rows, 2):
            name = tidy(row[0]) if row else ""
            if name and name != "<>":
                names.setdefault(name, f"{sheet}!A{index}")
    if not names:
        raise ValueError(f"No corporate brand names in {path.name}")

    initialize(db)
    source_id = workbook_source(db, path, "Corporate brands")
    db.execute("DELETE FROM corporate_brand")
    db.executemany("INSERT INTO corporate_brand(name,source_id,locator) VALUES (?,?,?)",
                   ((name, source_id, cell) for name, cell in names.items()))
    return len(names)


# Use the GS make family first. These spellings and group names are specific
# to corporate uploads and must not broaden part compatibility in the catalogue.
OE_NAMES = {
    "hyundaikia": "Hyundai-Kia", "huyndai": "Hyundai-Kia",
    "huyndaikia": "Hyundai-Kia", "nuyindas": "Hyundai-Kia",
    "mercedesbenz": "Mercedes",
    "alfaromeo": "Alfa/Fiat/Lancia", "fiat": "Alfa/Fiat/Lancia", "lancia": "Alfa/Fiat/Lancia",
    "chery": "Chery/Exeed", "exeed": "Chery/Exeed",
}

# The part matcher drops everything in parentheses. For uploads, only drop
# qualifiers from known supplier labels, never an arbitrary second make.
QUALIFIED_OE = {compact(label): brand_family(label) for label in (
    "AUDI (FAW)", "AUDI (SAIC)", "BMW (BRILLIANCE)", "Freightliner (LCV)",
    "JAGUAR (CHERY)", "JEEP (BAW)", "JEEP (BBDC)", "JEEP (BJC)", "JEEP (GAC FCA)",
    "LAND ROVER (CHERY)", "Li Auto (Li Xiang)", "MERCEDES-BENZ (BBDC)",
    "MERCEDES-BENZ (FJDA)", "VW (ANHUI)", "VW (FAW)", "VW (SVW)", "Volkswagen (VW)",
)}


@lru_cache(maxsize=1)
def _index(names):
    # Reuse the index across article requests until the dictionary changes.
    def unique(key):
        groups = defaultdict(list)
        for name in names:
            groups[key(name)].append(name)
        return {k: values[0] for k, values in groups.items() if k and len(values) == 1}

    return unique(normalize), unique(compact)


class BrandMap:
    def __init__(self, db):
        names = tuple(row[0] for row in db.execute("SELECT name FROM corporate_brand ORDER BY name"))
        self.spellings, self.keys = _index(names)

    def resolve(self, brand, *, oe):
        key = compact(brand or "")
        if not key:
            return None
        spelling = self.spellings.get(normalize(brand))
        if oe:
            family = QUALIFIED_OE.get(key) or brand_family(key)
            preferred = self.spellings.get(normalize(OE_NAMES.get(family, "")))
            if preferred:
                return preferred
            if family in self.keys:
                return self.keys[family]
        # A compact key can identify multiple corporate names (Frig air,
        # Frigair). Only an unambiguous spelling can resolve such a collision.
        return spelling or self.keys.get(key)

    def annotate(self, article):
        for field in ("original_cross_references", "aftermarket_cross_references"):
            for group in article[field]:
                for claim in group:
                    claim["corporate_brand"] = self.resolve(claim["brand"], oe=claim["kind"] != "aftermarket")
