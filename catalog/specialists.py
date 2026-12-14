from collections import defaultdict
from hashlib import sha256
import json
import mimetypes
from pathlib import Path
import re

from catalog import ROOT, add_claim, add_source, compact, normalize, tidy
from photos import ALLOWED_IMAGES


SPECIALISTS = ROOT / "data-collection"
LEGACY_SPECIALISTS = SPECIALISTS / "Air suspension specialists"
CAPTURES = {"Arnott": "pages", "Bilstein": "results"}
ORIGINS = tuple(f"{brand} catalog" for brand in CAPTURES)
PART_TYPES = {
    "air suspension strut": "SHS",
    "air spring, suspension": "SHA",
    "compressor, compressed air system": "ASC",
    "valve, compressed air system": "AVB",
}
BRAND_FAMILIES = {
    "audi": "vag", "vw": "vag", "volkswagen": "vag", "bentley": "vag", "skoda": "vag", "seat": "vag",
    "maybach": "mercedesbenz", "rangerover": "landrover", "lexus": "toyota",
    "jeep": "chrysler", "dodge": "chrysler", "ram": "chrysler",
    "generalmotors": "gm", "chevrolet": "gm", "cadillac": "gm", "gmc": "gm",
    "fordusa": "ford", "lincoln": "ford",
}
CONTACT_FIELDS = {"city", "country", "email", "internet", "name", "postal code", "street", "telephone"}


def brand_family(brand):
    key = compact(brand.split("(", 1)[0])
    return BRAND_FAMILIES.get(key, key)


def position_axes(position):
    value = compact(position)
    return tuple({part for part in options if part in value}
                 for options in (("front", "rear"), ("left", "right")))


def compatible_position(source, gs):
    return all(not offered or not required or offered & required
               for offered, required in zip(position_axes(source), position_axes(gs)))


def existing_references(db):
    from assemblies import routes
    assembly_only = {(child, key) for child, key, _ in routes(db)}
    index = defaultdict(lambda: defaultdict(set))
    for row in db.execute(
        """SELECT DISTINCT c.gs_code, x.brand, x.search_key
           FROM claim c JOIN original_cross_reference x ON c.id = x.claim_id
           JOIN evidence e ON c.id = e.claim_id JOIN source s ON s.id = e.source_id
           WHERE c.kind = 'oe' AND s.origin NOT IN (?, ?)
           AND (s.origin NOT IN ('Matched aftermarket', 'GS edit')
                OR EXISTS (SELECT 1 FROM catalog_claim v WHERE v.id=c.id AND v.status='confirmed'))
           AND c.id NOT IN (SELECT json_extract(ed.raw,'$.replaces') FROM evidence ed
                            JOIN source es ON es.id=ed.source_id WHERE es.origin='GS edit'
                            AND json_extract(ed.raw,'$.replaces') IS NOT NULL)
           AND NOT EXISTS (SELECT 1 FROM catalog_claim v WHERE v.id = c.id AND v.status = 'rejected')""",
        ORIGINS,
    ):
        if (row["gs_code"], row["search_key"]) not in assembly_only:
            index[row["search_key"]][row["gs_code"]].add(brand_family(row["brand"]))
    return index


def matching_articles(article, prefix, position, index, positions):
    matches = defaultdict(set)
    for brand, numbers in article["oe_numbers"].items():
        family = brand_family(brand)
        if not family:
            continue
        for number in numbers:
            key = compact(number)
            if not key:
                continue
            variants = [key]
            if family == "mercedesbenz" and re.fullmatch(r"a?\d{10}(?:\d{2})?", key):
                variants.append(key[1:] if key.startswith("a") else f"a{key}")
            branded = set()
            unbranded = set()
            for variant in variants:
                for gs_code, brands in index.get(variant, {}).items():
                    if not gs_code.startswith(prefix) or not compatible_position(position, positions.get(gs_code, "")):
                        continue
                    if family in brands:
                        branded.add(gs_code)
                    elif brands == {""} and variant == key and len(key) >= 7:
                        unbranded.add(gs_code)
            for gs_code in branded:
                matches[gs_code].add((brand, number, "brand and OE number"))
            for gs_code in unbranded:
                matches[gs_code].add((brand, number, "unbranded OE number"))
    return matches


def existing_pairs(db):
    """A supplier article can be a candidate on more than one GS article."""
    return {(compact(brand), key, code) for brand, key, code in db.execute(
        "SELECT label, search_key, gs_code FROM catalog_claim WHERE kind='aftermarket'")}


def detail_type(brand, article):
    if brand == "Bilstein":
        return tidy(article.get("product_type"))
    description = tidy(article.get("description")).splitlines()
    return tidy(description[1]) if len(description) > 1 and normalize(description[0]) == "arnott" else ""


def photo(db, root, gs_code, source_id, locator, scope, image):
    if not image or not image.get("path"):
        return False
    path = (root / image["path"]).resolve()
    mime = mimetypes.guess_type(path)[0]
    if not path.is_relative_to(root / "images") or mime not in ALLOWED_IMAGES:
        raise ValueError(f"Unexpected image path for {scope}: {path}")
    if not path.is_file():
        return False
    content = path.read_bytes()
    if not content:
        return False
    photo_id = sha256(content).hexdigest()
    db.execute("INSERT OR IGNORE INTO photo VALUES (?, ?, ?)", (photo_id, mime, content))
    db.execute(
        "INSERT OR IGNORE INTO article_photo VALUES (?, ?, ?, ?, ?)",
        (gs_code, photo_id, source_id, f"{locator} · {image['path']}", scope),
    )
    return True


def add_article(db, gs_code, source_id, locator, raw, article, brand, number, product_type, position,
                *, image_root=None):
    scope = f"{brand} {number}"
    qualifiers = {"catalogue_article": scope}
    if position:
        qualifiers["fitting_position"] = position
    common = dict(source_id=source_id, locator=locator, qualifiers=qualifiers)
    add_claim(db, gs_code, "aftermarket", number, label=brand, relationship="unspecified", raw=raw, **common)
    fields = {"Product type": product_type}
    fields.update(article.get("info", {}))
    fields.update(article["criteria"])
    fields.pop("Part Number", None)
    if article.get("status"):
        fields["Parts state"] = article["status"]
    if article.get("replacements"):
        fields["Replacement numbers"] = ", ".join(article["replacements"])
    for label, value in fields.items():
        if label and normalize(label) not in CONTACT_FIELDS:
            add_claim(db, gs_code, "technical", value, label=f"{brand}: {label}",
                      raw={label: value}, **common)
    for vehicle in article.get("vehicles", []):
        value = " ".join(tidy(vehicle.get(key)) for key in ("brand", "vehicle", "years")).strip()
        add_claim(db, gs_code, "application", value, label=f"{brand} fitment", raw=vehicle,
                  **(common | {"qualifiers": qualifiers | vehicle}))
    image = article.get("images") or article.get("image")
    images = image if isinstance(image, list) else [image]
    return sum(photo(db, image_root or SPECIALISTS / brand, gs_code, source_id, locator,
                     f"{scope} cross-reference", item) for item in images)


def capture_source(db, brand, path, content):
    origin = f"{brand} catalog"
    revision = sha256(content).hexdigest()
    legacy = (LEGACY_SPECIALISTS / path.relative_to(SPECIALISTS)).relative_to(ROOT).as_posix()
    previous = db.execute(
        "SELECT id FROM source WHERE origin = ? AND location = ? AND revision = ?",
        (origin, legacy, revision),
    ).fetchone()
    if previous:
        return previous["id"]
    return add_source(db, origin, path.relative_to(ROOT).as_posix(), revision)


def import_specialists(db, *, dry_run=False):
    index = existing_references(db)
    positions = dict(db.execute(
        """SELECT c.gs_code, t.value FROM claim c JOIN tech_info t ON c.id = t.claim_id
           JOIN evidence e ON c.id = e.claim_id JOIN source s ON s.id = e.source_id
           WHERE t.field = 'Fitting position' AND s.origin = 'Factory order' ORDER BY c.id"""
    ))
    with db:
        for brand, folder in CAPTURES.items():
            paths = sorted((SPECIALISTS / brand / folder).glob("*.json"))
            if not paths:
                raise ValueError(f"No {brand} captures found in {folder}")
            seen = existing_pairs(db)
            photos = 0
            articles = set()
            covered = set()
            links = set()
            for path in paths:
                content = path.read_bytes()
                record = json.loads(content)
                source_id = None
                for line, article in enumerate([record] if brand == "Arnott" else record["articles"], start=1):
                    number = tidy(article["article"])
                    articles.add(number)
                    if brand == "Bilstein" and normalize(tidy(article.get("brand"))) != "bilstein":
                        continue
                    product_type = detail_type(brand, article)
                    prefix = PART_TYPES.get(normalize(product_type))
                    if not number or prefix is None:
                        continue
                    position = tidy(article["criteria"].get("Fitting Position"))
                    matches = matching_articles(article, prefix, position, index, positions)
                    if not matches:
                        continue
                    for gs_code, matched in sorted(matches.items()):
                        key = (compact(brand), compact(number), gs_code)
                        if key in seen:
                            continue
                        seen.add(key)
                        covered.add(gs_code)
                        links.add((gs_code, number))
                        if dry_run:
                            continue
                        if source_id is None:
                            source_id = capture_source(db, brand, path, content)
                        locator = f"Article {number}" if brand == "Arnott" else f"articles[{line - 1}] · {number}"
                        raw = {
                            "article": number, "product_type": product_type, "fitting_position": position,
                            "oe_numbers": article["oe_numbers"],
                            "matched_oe": [
                                {"brand": make, "number": oe, "basis": basis}
                                for make, oe, basis in sorted(matched)
                            ],
                            "image": article.get("images") or article.get("image"),
                        }
                        if brand == "Bilstein":
                            raw.update(lookup_oem=record["oem"], search_url=record.get("search_url"))
                        elif article.get("description"):
                            raw["description"] = article["description"]
                        if add_article(db, gs_code, source_id, locator, raw, article, brand,
                                       number, product_type, position):
                            photos += 1
            print(f"{brand}: {len(paths)} capture files, {len(articles)} distinct catalogue articles, "
                  f"{len(links)} new cross-reference pairs across {len(covered)} GS articles, "
                  f"{len({number for _, number in links})} catalogue articles linked"
                  + ("" if dry_run else f", {photos} local photo links"))
