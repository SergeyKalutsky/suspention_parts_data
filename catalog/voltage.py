from collections import Counter
import csv
import hashlib
import mimetypes
from pathlib import Path, PureWindowsPath

from catalog import ROOT, add_claim, add_source, normalize
from photos import ALLOWED_IMAGES


VOLTAGE = ROOT / "data-collection" / "voltage"
CSV_DIR = VOLTAGE / "csv"
OE_BRANDS = {
    "mercedes benz", "vag", "land rover", "porsche", "bmw", "chrysler", "gm",
    "nissan", "jaguar", "toyota", "li auto (li xiang)", "zeekr", "fiat", "volvo",
    "kia", "ford", "tesla", "hyundai", "geely", "iveco",
}


def read_rows(name):
    with (CSV_DIR / f"{name}.csv").open(encoding="utf-8-sig", newline="") as stream:
        yield from enumerate(csv.DictReader(stream), start=2)


def audited_pages():
    # The append-only exports can retain an earlier capture's filename.
    pages = {}
    for _, row in read_rows("capture_audit"):
        if row["status"] == "match":
            pages[normalize(row["voltage_article"])] = row
    return pages


def listing_source(db, row, pages, sources):
    article = normalize(row["voltage_article"] or row.get("filename_article", ""))
    page = pages.get(article, row)
    filename = PureWindowsPath(page["source_file"])
    if not article or normalize(filename.stem) != article:
        raise ValueError(f"Unverified Voltage page for {article}: {filename}")
    row.update(source_file=page["source_file"], source_url=page["source_url"])
    capture = VOLTAGE / "pages" / filename.name
    location = capture.relative_to(ROOT).as_posix() if capture.is_file() else row["source_url"]
    if location not in sources:
        revision = hashlib.sha256(capture.read_bytes()).hexdigest() if capture.is_file() else ""
        sources[location] = add_source(db, "Voltage catalog", location, revision)
    return sources[location]


def present_fields(row, *fields):
    return {field: row[field] for field in fields if row[field]}


def observations(name, row):
    if name == "products":
        yield "technical", "Voltage product", row["product_name"], "as_reported", present_fields(
            row, "catalog_code", "condition"
        )
    elif name == "characteristics":
        label = "Fitting position" if row["characteristic_code"] in {"ax", "is"} else row["characteristic"]
        yield "technical", label, row["value"], "as_reported", present_fields(row, "characteristic_code")
    elif name == "cross_references":
        kind = "oe" if normalize(row["brand"]) in OE_BRANDS else "aftermarket"
        if not row["brand"]:
            yield "technical", "Unclassified Voltage cross-reference", row["cross_article"], "as_reported", {}
        else:
            yield kind, row["brand"], row["cross_article"], "unspecified", {}
    elif name == "applications":
        yield "application", "Voltage fitment", row["application_text"], "as_reported", present_fields(
            row, "vehicle", "engine", "power_hp", "year_from", "year_to"
        )
    elif name == "application_notes":
        yield "application", "Voltage fitment", row["application_block"], "as_reported", {}
    elif name == "components":
        yield "technical", "Voltage component", row["component_article"], "as_reported", present_fields(
            row, "parent_variant", "description", "component_url"
        )
    elif name == "attachments":
        yield "technical", "Voltage document", row["label"], "as_reported", present_fields(row, "attachment_url")
    elif name == "related_articles":
        if row["relationship"] == "analog":
            yield "aftermarket", "Voltage", row["related_article"], "unspecified", present_fields(row, "related_url")
        else:
            yield "technical", "Voltage assembly reference", row["related_article"], "as_reported", present_fields(
                row, "relationship", "related_url"
            )
    elif name == "capture_audit" and row["status"] == "no_product":
        yield "technical", "Voltage lookup", "No exact product found", "as_reported", {}


def import_voltage(db):
    stats = Counter()
    skipped = set()
    sources = {}
    pages = audited_pages()
    article_map = {}
    for row in db.execute(
        "SELECT gs_code, value FROM catalog_claim WHERE kind = 'identifier' AND label = 'Вольтаж (order field)'"
    ):
        key = normalize(row["value"])
        if key in article_map and article_map[key] != row["gs_code"]:
            raise ValueError(f"Voltage code {row['value']} matches multiple GS articles.")
        article_map[key] = row["gs_code"]

    tables = ("products", "characteristics", "cross_references", "applications", "application_notes",
              "components", "related_articles", "attachments", "capture_audit", "images")
    with db:
        for name in tables:
            for record_number, row in read_rows(name):
                article = row["voltage_article"] or row.get("filename_article", "")
                gs = article_map.get(normalize(article))
                if not gs:
                    skipped.add(article)
                    continue
                locator = f"{name}.csv record {record_number}"
                source_id = listing_source(db, row, pages, sources)
                if name == "images":
                    path = (CSV_DIR / row["local_path"]).resolve()
                    mime = mimetypes.guess_type(path)[0]
                    if not path.is_relative_to(CSV_DIR / "images") or mime not in ALLOWED_IMAGES:
                        raise ValueError(f"Invalid image path at {locator}: {path}")
                    content = path.read_bytes()
                    if not content:
                        raise ValueError(f"Empty image at {locator}: {path}")
                    photo_id = hashlib.sha256(content).hexdigest()
                    db.execute("INSERT OR IGNORE INTO photo VALUES (?, ?, ?)", (photo_id, mime, content))
                    scope = "Voltage product"
                    if row["role"] == "cross_reference":
                        scope = f"Voltage cross-reference: {row['brand']} {row['photo_article']}".strip()
                    elif row["role"] != "product":
                        raise ValueError(f"Unexpected image role at {locator}: {row['role']}")
                    db.execute(
                        "INSERT OR IGNORE INTO article_photo VALUES (?, ?, ?, ?, ?)",
                        (gs, photo_id, source_id, f"{locator} · {row['image_url']}", scope),
                    )
                else:
                    for kind, label, value, relationship, qualifiers in observations(name, row):
                        add_claim(db, gs, kind, value, label=label, relationship=relationship, qualifiers=qualifiers,
                                  source_id=source_id, locator=locator, raw=row)
                stats[name] += 1
    for name in tables:
        print(f"{name}: {stats[name]} matched records")
    if skipped:
        print("Skipped unlinked Voltage codes: " + ", ".join(sorted(skipped)))
