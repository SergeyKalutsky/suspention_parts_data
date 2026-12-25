import argparse
from contextlib import closing, contextmanager
import hashlib
from ipaddress import IPv4Address, IPv4Interface
import json
from pathlib import Path
import re
import sqlite3
import unicodedata


ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data" / "catalog.sqlite3"
SOURCE_DIR = ROOT / "data" / "source"
ORDER_FILE = "Сводная запрос пневма исходник.xlsx"
CATEGORIES = {"SHS": "Стойки", "SHA": "Баллоны", "ASC": "Компрессоры", "AVB": "Блоки клапанов"}
GS_CODE = re.compile(r"(SHS|SHA|ASC|AVB)\d+")
ARTICLE_KINDS = {"identifier", "oe", "oe_text", "aftermarket"}
CLAIM_TABLES = {
    "identifier": ("tech_info", "field", "value"),
    "technical": ("tech_info", "field", "value"),
    "oe": ("original_cross_reference", "brand", "number"),
    "oe_text": ("original_cross_reference", "brand", "number"),
    "aftermarket": ("aftermarket_cross_reference", "brand", "number"),
    "application": ("application", "field", "value"),
}


def connect(path, *, read_only=False):
    uri = path.resolve().as_uri() + "?mode=ro" if read_only else path
    connection = sqlite3.connect(uri, uri=read_only)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def tidy(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def compact(value):
    return "".join(char for char in normalize(value) if char.isalnum())


def original_numbers(numbers):
    """Keep one supplied spelling per key, preferring a formatted version."""
    result = {}
    for number in numbers:
        key = compact(number)
        if key and (key not in result or (result[key].isalnum() and not number.isalnum())):
            result[key] = number
    return result


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def add_source(db, origin, location, revision=""):
    values = (origin, location, revision)
    db.execute("INSERT OR IGNORE INTO source(origin, location, revision) VALUES (?, ?, ?)", values)
    return db.execute(
        "SELECT id FROM source WHERE origin = ? AND location = ? AND revision = ?", values
    ).fetchone()["id"]


def add_claim(db, gs_code, kind, value, *, source_id, locator, raw,
              label="", relationship="as_reported", qualifiers=None):
    value = tidy(value)
    if not value:
        return
    if kind not in CLAIM_TABLES:
        raise ValueError(f"Unknown claim kind: {kind}")
    if qualifiers is not None and not isinstance(qualifiers, dict):
        raise ValueError("Qualifiers must be a JSON object.")
    key = compact(value) if kind in ARTICLE_KINDS else normalize(value)
    table, label_column, value_column = CLAIM_TABLES[kind]
    qualifiers_json = encode(qualifiers or {})
    record = db.execute(
        f"""SELECT c.id FROM claim c JOIN {table} v ON c.id = v.claim_id
            WHERE c.gs_code = ? AND c.kind = ? AND c.relationship = ? AND c.qualifiers = ?
              AND v.{label_column} = ? AND v.{value_column} = ?""",
        (gs_code, kind, relationship, qualifiers_json, label, value),
    ).fetchone()
    if record:
        claim_id = record["id"]
    else:
        claim_id = db.execute(
            "INSERT INTO claim(gs_code, kind, relationship, qualifiers) VALUES (?, ?, ?, ?)",
            (gs_code, kind, relationship, qualifiers_json),
        ).lastrowid
        db.execute(
            f"INSERT INTO {table}(claim_id, {label_column}, {value_column}, search_key) VALUES (?, ?, ?, ?)",
            (claim_id, label, value, key),
        )
    db.execute(
        """INSERT INTO evidence(claim_id, source_id, locator, raw) VALUES (?, ?, ?, ?)
           ON CONFLICT DO NOTHING""",
        (claim_id, source_id, locator, encode(raw)),
    )
    return claim_id


def inherited_cells(ranges, read):
    """Map covered cells to their source range. Coordinates are zero-based, ends exclusive."""
    cells = {}
    for top, end, col, right in ranges:
        if right != col + 1 or end <= top + 1 or col not in (2, 3, 4):
            continue
        raw = read(top, col)
        if tidy(raw):
            letter = chr(65 + col)
            for row in range(top + 1, end):
                cells[row, col] = (raw, f"{letter}{top+1}:{letter}{end}")
    return cells


@contextmanager
def workbook_rows(path, *, inherited=None):
    if path.suffix.lower() == ".xls":
        import xlrd

        book = xlrd.open_workbook(path, on_demand=True, formatting_info=inherited is not None)
        try:
            sheet = book.sheet_by_index(0)
            if inherited is not None:
                inherited.update(inherited_cells(sheet.merged_cells, sheet.cell_value))
            yield sheet.name, (sheet.row_values(index) for index in range(sheet.nrows))
        finally:
            book.release_resources()
    else:
        from openpyxl import load_workbook

        book = load_workbook(path, read_only=inherited is None, data_only=True)
        try:
            sheet = book.worksheets[0]
            if inherited is not None:
                ranges = ((m.min_row-1, m.max_row, m.min_col-1, m.max_col)
                          for m in sheet.merged_cells.ranges)
                inherited.update(inherited_cells(ranges, lambda r, c: sheet.cell(r+1, c+1).value))
            yield sheet.title, sheet.values
        finally:
            book.close()


def workbook_source(db, path, origin):
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return add_source(db, origin, path.relative_to(ROOT).as_posix(), digest)


def import_order(db):
    path = SOURCE_DIR / ORDER_FILE
    source_id = workbook_source(db, path, "Factory order")
    supplier_codes = {}
    with workbook_rows(path) as (sheet, rows):
        header = next(rows)
        expected = ("Вид номенклатуры", "GS Code", "Сторона", "Применяемость",
                    "YOUKEY Code", "Linyi Tianyi Code", "Вольтаж")
        if tuple(header[:7]) != expected:
            raise ValueError(f"Unexpected order headers in {path.name} / {sheet}: {header}")
        for number, row in enumerate(rows, start=2):
            category, code, position, application, youkey, linyi, voltage = map(tidy, row[:7])
            if not any((category, code, position, application, youkey, linyi, voltage)):
                continue
            match = GS_CODE.fullmatch(code)
            if not match or CATEGORIES[match[1]] != category or code in supplier_codes:
                raise ValueError(f"Unexpected or duplicate GS article at {sheet}!B{number}: {code}")
            db.execute(
                """INSERT INTO article VALUES (?, ?, ?)
                   ON CONFLICT(code) DO UPDATE SET category=excluded.category, order_row=excluded.order_row""",
                (code, category, number),
            )
            supplier_codes[code] = {"YOUKEY": youkey, "Linyi Tianyi": linyi}
            fields = (
                ("C", "technical", "Fitting position", position),
                ("D", "application", "Factory application", application),
                ("E", "identifier", "YOUKEY", youkey),
                ("F", "identifier", "Linyi Tianyi", linyi),
                ("G", "identifier", "Вольтаж (order field)", voltage),
            )
            for index, (col, kind, label, value) in enumerate(fields, start=2):
                add_claim(db, code, kind, value, label=label, source_id=source_id,
                          locator=f"{sheet}!{col}{number}", raw=row[index])
    if not supplier_codes:
        raise ValueError("The order contains no GS articles.")
    return supplier_codes


def spaced_oe(value):
    parts = value.split()
    return (len(parts) > 1 and 7 <= len(compact(value)) <= 14
            and sum(c.isdigit() for c in value) >= 5
            and all(re.fullmatch(r"[A-Z0-9-]{1,6}", p) for p in parts)
            and not all(len(p) >= 6 for p in parts))


def oe_values(value):
    for group in re.split(r"[\n,，、;/；]+", tidy(value)):
        group = group.strip()
        if not group:
            continue
        parts = group.split()
        if all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{5,24}", part)
               and any(char.isdigit() for char in part) for part in parts):
            yield from (("oe", part) for part in dict.fromkeys(parts))
        elif spaced_oe(group):
            yield "oe", group
        else:
            yield "oe_text", group


# File marker, supplier, GS prefix, supplier-code column, imported columns.
# Indexes are zero-based. OE lists are kept as candidates with the entire cell as evidence.
CATALOGS = (
    ("Linyi Tianyi", "Linyi Tianyi", "", 7, {
        1: ("technical", "Supplier part type"), 2: ("application", "Model"),
        3: ("application", "Chassis"), 4: ("application", "Model year"),
        5: ("technical", "Fitting position"), 6: ("technical", "Net weight (kg)"),
        8: ("application", "Supplier description"), 9: ("oe", ""),
        11: ("technical", "Packaging dimensions"),
    }),
    ("1Strut", "YOUKEY", "SHS", 1, {
        2: ("oe", ""), 3: ("technical", "Fitting position"), 4: ("application", "Supplier application"),
    }),
    ("Valve Block", "YOUKEY", "AVB", 1, {
        2: ("oe", ""), 3: ("technical", "Pipe ports"), 4: ("application", "Supplier application"),
    }),
    ("Air Spring1", "YOUKEY", "SHA", 1, {
        2: ("oe", ""), 3: ("technical", "Fitting position"), 4: ("application", "Supplier application"),
    }),
    ("Air Compressor1", "YOUKEY", "ASC", 1, {
        2: ("oe", ""), 3: ("technical", "Compressor configuration"), 4: ("application", "Supplier application"),
    }),
    ("repair kits", "YOUKEY", "SHA", 0, {
        1: ("oe", ""), 2: ("application", "Repair kit description"),
        4: ("technical", "Repair kit note"),
    }),
)


def field_value(row, index):
    return row[index] if index < len(row) else None


def is_kit_quotation(path):
    # This quotation excludes the spring itself. Linyi's "repair kit" rows
    # describe the replacement air spring and supply valid OE references.
    return normalize(path.stem) == "gs repair kits quotation 0904"


def keep_kit_cell(db, gs_code, source_id, locator, raw):
    # Keep the original cell for audit without creating searchable part numbers.
    db.execute("""CREATE TABLE IF NOT EXISTS repair_kit_cell (
        gs_code TEXT NOT NULL REFERENCES article(code),
        source_id INTEGER NOT NULL REFERENCES source(id),
        locator TEXT NOT NULL, raw TEXT NOT NULL,
        PRIMARY KEY(gs_code, source_id, locator, raw))""")
    db.execute("INSERT OR IGNORE INTO repair_kit_cell VALUES (?,?,?,?)",
               (gs_code, source_id, locator, encode(raw)))


def youkey_keys(value):
    """Keep the original lookup and accept complete code lines, never partial suffixes."""
    value = tidy(value)
    keys = {normalize(value)} if value else set()
    for line in value.splitlines():
        key = normalize(line)
        if key.startswith("(") and key.endswith(")"):
            key = key[1:-1].strip()
        if re.fullmatch(r"[a-z]+[0-9][a-z0-9-]*", key):
            keys.add(key)
    return keys


def conflicting_side(order, supplier):
    sides = {"left", "right"}
    expected = sides.intersection(re.findall(r"[a-z]+", normalize(order)))
    actual = sides.intersection(re.findall(r"[a-z]+", normalize(supplier)))
    return bool(expected and actual and expected.isdisjoint(actual))


def import_supplier(db, path, specification, supplier_codes, *, merged_only=False, multiline_only=False):
    marker, supplier, prefix, code_column, fields = specification
    kit_only = is_kit_quotation(path)
    source_id = workbook_source(db, path, supplier)
    lookup = {}
    for gs_code, codes in supplier_codes.items():
        if gs_code.startswith(prefix) and codes[supplier]:
            keys = youkey_keys(codes[supplier]) if supplier == "YOUKEY" else {normalize(codes[supplier])}
            for key in keys:
                lookup.setdefault(key, set()).add(gs_code)
    positions = dict(db.execute("""SELECT gs_code,value FROM catalog_claim
        WHERE kind='technical' AND label='Fitting position' AND id IN (
            SELECT claim_id FROM evidence JOIN source ON source.id=evidence.source_id
            WHERE origin='Factory order')""")) if supplier == "YOUKEY" else {}
    matches = set()
    inherited = {} if supplier == "YOUKEY" and code_column == 1 else None
    with workbook_rows(path, inherited=inherited) as (sheet, rows):
        for row_number, row in enumerate(rows, start=1):
            supplier_code = tidy(field_value(row, code_column))
            keys = youkey_keys(supplier_code) if supplier == "YOUKEY" else {normalize(supplier_code)}
            for gs_code in sorted({gs for key in keys for gs in lookup.get(key, ())}):
                alias = normalize(supplier_code) != normalize(supplier_codes[gs_code][supplier])
                if multiline_only and not alias:
                    continue
                if alias and prefix in ("SHA", "SHS"):
                    side = tidy(field_value(row, 3 if code_column == 1 else 4))
                    if conflicting_side(positions.get(gs_code, ""), side):
                        print(f"Skipped {gs_code} {path.name} {sheet}!{row_number}: "
                              f"{positions[gs_code]} vs {side}")
                        continue
                matches.add(gs_code)
                qualifiers = {"supplier_code": supplier_code}
                if kit_only:
                    qualifiers["scope"] = "Repair kit quotation"
                for column, (kind, label) in fields.items():
                    raw = field_value(row, column)
                    locator = f"{sheet}!{chr(65 + column)}{row_number}"
                    shared = inherited and inherited.get((row_number-1, column))
                    if shared and not tidy(raw):
                        raw, address = shared
                        locator = f"{sheet}!{address}"
                    elif merged_only:
                        continue
                    if kind == "oe" and kit_only:
                        if tidy(raw):
                            keep_kit_cell(db, gs_code, source_id, locator, raw)
                    elif kind == "oe":
                        for claim_kind, value in oe_values(raw):
                            if (shared or alias) and claim_kind == "oe":
                                # Reviewed factory rows may already carry a manually assigned brand.
                                existing = db.execute("""
                                    SELECT DISTINCT c.id FROM claim c
                                    JOIN original_cross_reference x ON x.claim_id=c.id
                                    JOIN evidence e ON e.claim_id=c.id JOIN source s ON s.id=e.source_id
                                    WHERE c.gs_code=? AND c.kind='oe' AND x.search_key=?
                                    AND (s.origin IN ('Factory order','YOUKEY','Linyi Tianyi')
                                         OR (? AND s.origin IN ('GS edit','Matched aftermarket','Reviewed catalogue')))
                                """, (gs_code, compact(value), alias)).fetchall()
                                if len(existing) == 1:
                                    db.execute("""INSERT INTO evidence(claim_id,source_id,locator,raw)
                                                  VALUES (?,?,?,?) ON CONFLICT DO NOTHING""",
                                               (existing[0][0], source_id, locator, encode(raw)))
                                    continue
                            add_claim(db, gs_code, claim_kind, value, label=label, source_id=source_id,
                                      relationship="unspecified", locator=locator, raw=raw)
                    else:
                        add_claim(db, gs_code, kind, raw, label=label, source_id=source_id,
                                  locator=locator, raw=raw, qualifiers=qualifiers)
    return len(matches)


def backfill_youkey(db, *, multiline_only=False):
    """Recover either shared cells or previously unmatched code aliases."""
    import legacy_photos

    codes = {row["gs_code"]: {"YOUKEY": row["value"]} for row in db.execute(
        "SELECT gs_code,value FROM catalog_claim WHERE kind='identifier' AND label='YOUKEY'")}
    for path in sorted(SOURCE_DIR.iterdir()):
        spec = next((s for s in CATALOGS if s[1] == "YOUKEY" and s[0] in path.name
                     and (multiline_only or s[3] == 1)), None)
        if spec:
            import_supplier(db, path, spec, codes, merged_only=not multiline_only, multiline_only=multiline_only)
    legacy_photos.attach(db, merged_only=not multiline_only, multiline_only=multiline_only)


def initialize_schema(db):
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    if "label" not in {row["name"] for row in db.execute("PRAGMA table_info(claim)")}:
        db.executescript(schema)
        return
    db.execute("PRAGMA foreign_keys = OFF")
    db.execute("PRAGMA legacy_alter_table = ON")
    try:
        db.executescript(
            """BEGIN IMMEDIATE;
               DROP VIEW catalog_claim;
               DROP INDEX claim_by_article;
               ALTER TABLE claim RENAME TO previous_claim;"""
            + schema
            + """INSERT INTO claim(id, gs_code, kind, relationship, qualifiers)
                 SELECT id, gs_code, kind, relationship, qualifiers FROM previous_claim;"""
        )
        for kind, (table, label, value) in CLAIM_TABLES.items():
            db.execute(
                f"""INSERT INTO {table}(claim_id, {label}, {value}, search_key)
                    SELECT id, label, value, search_key FROM previous_claim WHERE kind = ?""",
                (kind,),
            )
        db.execute("DROP TABLE previous_claim")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Catalog migration failed its foreign key check.")
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.execute("PRAGMA legacy_alter_table = OFF")
        db.execute("PRAGMA foreign_keys = ON")


def seed(db):
    import corporate_brands
    import legacy_photos
    from photos import import_photos

    initialize_schema(db)
    with db:
        codes = import_order(db)
        print(f"Order: {len(codes)} GS articles")
        for path in sorted(SOURCE_DIR.iterdir()):
            spec = next((item for item in CATALOGS if item[0] in path.name), None)
            if path == corporate_brands.WORKBOOK:
                print(f"{path.name}: {corporate_brands.import_brands(db, path)} corporate brands")
            elif spec:
                print(f"{path.name}: {import_supplier(db, path, spec, codes)} GS code matches")
            elif "rubber sleeve" in path.name:
                workbook_source(db, path, "Rubber sleeve quotation")
                print(f"{path.name}: component quotation registered separately")
            elif path.name != ORDER_FILE:
                print(f"{path.name}: awaiting a verified supplier-column mapping")
    import_photos(db)
    with db:
        legacy_photos.attach(db)


def import_evidence(db, path):
    added = 0
    with db, path.open(encoding="utf-8-sig") as stream:
        for index, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                source = record.pop("source")
                for field in ("origin", "location"):
                    if not tidy(source.get(field)):
                        raise ValueError(f"Source {field} is required")
                if not tidy(record.get("locator")) or not tidy(record.get("value")):
                    raise ValueError("Value and source locator are required")
                record.setdefault("raw", record["value"])
                add_claim(db, source_id=add_source(db, **source), **record)
                added += 1
            except (TypeError, KeyError, ValueError, sqlite3.IntegrityError) as error:
                raise ValueError(f"{path.name}, line {index}: {error}") from error
    print(f"Imported {added} observations. Repeated evidence is deduplicated.")


def review_claim(db, args):
    with db:
        claim = db.execute("SELECT kind, relationship FROM claim WHERE id = ?", (args.claim_id,)).fetchone()
        if claim is None:
            raise ValueError(f"Unknown claim #{args.claim_id}")
        if args.status == "confirmed" and claim["kind"] in {"oe", "oe_text", "aftermarket"}:
            if claim["kind"] == "oe_text" or claim["relationship"] in {"unspecified", "as_reported"}:
                raise ValueError("Add a claim with the reviewed number and explicit relationship first.")
        if not args.reviewer.strip() or not args.note.strip():
            raise ValueError("Reviewer and review note are required.")
        db.execute(
            "INSERT INTO review(claim_id, status, reviewer, note) VALUES (?, ?, ?, ?)",
            (args.claim_id, args.status, args.reviewer, args.note),
        )


def main():
    parser = argparse.ArgumentParser(description="Maintain the GS suspension parts catalog")
    parser.add_argument("--db", type=Path, default=DATABASE)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed", help="Import the factory order and mapped supplier workbooks")
    backfill = commands.add_parser("backfill-youkey", help="Import merged YOUKEY fields and matching legacy photos")
    backfill.add_argument("--multiline", action="store_true", help="Only recover rows matched by individual code lines")
    commands.add_parser("structure", help="Update the catalog tables and import supplier photos")
    commands.add_parser("import-brands", help="Refresh corporate upload names from data/source/Брендс.xlsx")
    commands.add_parser("import-voltage", help="Import the saved Voltage CSV data and photos")
    specialists = commands.add_parser("import-specialists", help="Import saved Arnott and Bilstein articles")
    commands.add_parser("rematch", help="Index all saved suppliers and update OE matches")
    commands.add_parser("queues", help="Write all eligible GS OE numbers to supplier queues")
    specialists.add_argument("--dry-run", action="store_true", help="Preview matches without writing")
    evidence = commands.add_parser("import-evidence", help="Import observations from a UTF-8 JSONL file")
    evidence.add_argument("file", type=Path)
    review = commands.add_parser("review", help="Record a decision on a specific claim")
    review.add_argument("claim_id", type=int)
    review.add_argument("status", choices=("confirmed", "rejected", "needs_review"))
    review.add_argument("--reviewer", required=True)
    review.add_argument("--note", required=True)
    serve = commands.add_parser("serve", help="Open the local catalog")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--share-address", type=IPv4Address, help="Local office IPv4 address for a separate shared listener")
    serve.add_argument("--allow-client", type=IPv4Address, help="Only allow this coworker's IPv4 address")
    lan_mode = serve.add_mutually_exclusive_group()
    lan_mode.add_argument("--edit-lan", type=IPv4Interface, help="Separate editing listener on an office IP/prefix")
    lan_mode.add_argument("--view-lan", type=IPv4Interface, help="Read-only listener on an office IP/prefix")
    args = parser.parse_args()
    if args.command != "seed" and not args.db.is_file():
        parser.error("Database missing. Run the seed command first.")
    try:
        if args.command == "serve":
            from web import serve_catalog

            lan = args.edit_lan or args.view_lan
            if lan:
                if (args.share_address or args.allow_client or not lan.network.is_private
                        or lan.ip.is_loopback or lan.ip.is_unspecified or lan.ip.is_reserved):
                    parser.error("Use the LAN option alone with a private office interface and prefix.")
                if args.view_lan:
                    serve_catalog(args.db, args.port, lan.ip, view_network=lan.network)
                else:
                    serve_catalog(args.db, args.port, lan.ip, edit_network=lan.network)
                return
            if bool(args.share_address) != bool(args.allow_client):
                parser.error("Provide both --share-address and --allow-client for sharing.")
            if args.share_address:
                for address in (args.share_address, args.allow_client):
                    if not address.is_private or address.is_loopback or address.is_unspecified or address.is_reserved:
                        parser.error("Sharing requires private network addresses.")
            serve_catalog(args.db, args.port, args.share_address, args.allow_client)
            return
        with closing(connect(args.db)) as db:
            if args.command == "seed":
                seed(db)
            elif args.command == "backfill-youkey":
                with db:
                    backfill_youkey(db, multiline_only=args.multiline)
                print(f"{db.total_changes} rows added")
            elif args.command == "structure":
                from photos import import_photos

                initialize_schema(db)
                import_photos(db)
            elif args.command == "import-brands":
                from corporate_brands import import_brands

                with db:
                    count = import_brands(db)
                print(f"Imported {count} corporate brand names.")
            elif args.command == "import-voltage":
                from voltage import import_voltage

                import_voltage(db)
            elif args.command == "import-specialists":
                from matching import refresh, saved_captures
                refresh(db, (r for r in saved_captures() if r[0] in ("Arnott","Bilstein")), dry_run=args.dry_run)
            elif args.command == "rematch":
                from matching import refresh, saved_captures
                refresh(db, saved_captures())
            elif args.command == "queues":
                from matching import queues
                queues(db)
            elif args.command == "import-evidence":
                import_evidence(db, args.file)
            else:
                review_claim(db, args)
            if args.command in {"seed","structure","import-voltage","import-evidence","review"}:
                from matching import sync
                with db:
                    sync(db)
    except (ValueError, OSError, sqlite3.Error, ImportError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
