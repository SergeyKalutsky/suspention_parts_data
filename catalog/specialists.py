from collections import defaultdict
from hashlib import sha256
import mimetypes
import re

from catalog import ROOT, add_claim, compact, encode, normalize, tidy
from photos import ALLOWED_IMAGES


SPECIALISTS = ROOT / "data-collection"
PART_TYPES = {
    "air suspension strut": "SHS",
    "air spring, suspension": "SHA",
    "compressor, compressed air system": "ASC",
    "valve, compressed air system": "AVB",
}
BRAND_FAMILIES = {
    "hyundai": "hyundaikia", "kia": "hyundaikia", "kiahyundai": "hyundaikia",
    "huynday": "hyundaikia", "huyndaykia": "hyundaikia",
    "bent": "vag", "audifaw": "vag", "cupra": "vag", "toyot": "toyota",
    "porsche": "vag", "lambo": "vag", "lamborghini": "vag",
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


def matching_articles(article, prefix, position, index, positions):
    matches = defaultdict(set)
    for brand, numbers in article["oe_numbers"].items():
        family = brand_family(brand)
        for number in numbers:
            key = compact(number)
            if not key:
                continue
            variants = [key]
            if family == "mercedesbenz" and re.fullmatch(r"a?\d{10}(?:\d{2})?", key):
                variants.append(key[1:] if key.startswith("a") else f"a{key}")
            for variant in variants:
                for code, brands in index.get(variant, {}).items():
                    if not code.startswith(prefix) or not compatible_position(position, positions.get(code, "")):
                        continue
                    if family in brands or "" in brands or not family:
                        basis = "brand and OE number" if family and family in brands else "unbranded OE number"
                        matches[code].add((variant, brand, number, basis))
    return matches


def detail_type(brand, article):
    if brand == "Bilstein":
        return tidy(article.get("product_type"))
    description = tidy(article.get("description")).splitlines()
    if len(description) > 1 and normalize(description[0]) in {
        "arnott", "arnott original oes-product", "arnott original arnott product",
        "arnott original arnott eride product",
    }:
        return tidy(description[1])
    return ""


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
                *, image_root=None, cross_id=None):
    scope = f"{brand} {number}"
    qualifiers = {"catalogue_article": scope}
    if position:
        qualifiers["fitting_position"] = position
    common = dict(source_id=source_id, locator=locator, qualifiers=qualifiers)
    if cross_id is None:
        cross_id = add_claim(db, gs_code, "aftermarket", number, label=brand, relationship="unspecified", raw=raw, **common)
    else:
        db.execute("INSERT OR IGNORE INTO evidence(claim_id,source_id,locator,raw) VALUES (?,?,?,?)",
                   (cross_id, source_id, locator, encode(raw)))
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
    photos = sum(photo(db, image_root or SPECIALISTS / brand, gs_code, source_id, locator,
                     f"{scope} cross-reference", item) for item in images)
    return cross_id, photos
