"""Load moved supplier captures using their transfer manifest and conflict directory."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath

from catalog import ROOT, DATABASE, add_source, compact, connect, normalize, tidy
from specialists import (PART_TYPES, add_article, compatible_position, detail_type, existing_pairs,
                         existing_references, matching_articles)

TYPES = PART_TYPES | {
    "air spring strut": "SHS", "suspension strut, air suspension": "SHS",
    "air spring": "SHA", "compressor for air suspension": "ASC",
    "multiport valve": "AVB", "valve, compressed-air system": "AVB",
}
MAKES = {"MERCE": "Mercedes Benz", "PORSC": "Porsche", "JAGUA": "Jaguar"}
FOLDERS = {"aic/pages": "AIC", "arnott/pages": "Arnott",
           "febi/results": "FEBI", "miessler automotive/pages": "Miessler Automotive"}


def captures(manifest, conflicts):
    with manifest.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            rel = PureWindowsPath(row["File"])
            if rel.suffix != ".json" or len(rel.parts) != 4 or rel.parts[0] != "data-collection":
                continue
            brand = FOLDERS.get("/".join(rel.parts[1:3]).lower())
            if not brand:
                continue
            base = conflicts.resolve() if row["Status"] == "Conflict" else ROOT
            path = base.joinpath(*rel.parts)
            data = path.read_bytes()
            if sha256(data).hexdigest() != row["SHA256"].lower():
                raise ValueError(f"Changed capture: {path}")
            record = json.loads(data)
            rows = record["articles"] if brand == "FEBI" else [record]
            for article in rows:
                yield brand, path, row["SHA256"].lower(), article


def prepare(brand, item):
    if brand == "AIC":
        refs = defaultdict(list)
        for ref in item["oe_references"]:
            make = ref["manufacturer"]
            refs[MAKES.get(make, make)].append(ref["number"])
        item.update(article=item["article_number"], product_type=item["name"], oe_numbers=refs,
                    criteria={x["name"].rstrip(":"): x["value"] for x in item["specifications"]},
                    vehicles=item["applications"])
    if brand in ("FEBI", "AIC"):
        for vehicle in item["vehicles"]:
            vehicle.update(brand=vehicle["manufacturer"], vehicle=vehicle["model"],
                           years=vehicle.get("variant") or " - ".join(
                               vehicle.get(k, "") for k in ("built_from", "built_to")).strip(" -/"))
    if brand == "Arnott":
        return detail_type(brand, item)
    return item.get("product_type") or item.get("description", "")


def utility_matches(item, prefix, position, index, positions):
    # Utility lists mix supplier codes and OE numbers. Never promote them to OE claims.
    matches = defaultdict(set)
    for number in item["utility_numbers"]:
        key = compact(number)
        if len(key) < 7 or not any(c.isdigit() for c in key):
            continue
        codes = [code for code in index.get(key, {}) if code.startswith(prefix)
                 and compatible_position(position, positions.get(code, ""))]
        for code in codes:
            matches[code].add(("", number, "utility number matches compatible OE"))
    return matches


def load(db, args):
    index = existing_references(db)
    positions = dict(db.execute("""SELECT c.gs_code,t.value FROM claim c
        JOIN tech_info t ON c.id=t.claim_id JOIN evidence e ON c.id=e.claim_id
        JOIN source s ON s.id=e.source_id WHERE t.field='Fitting position'
        AND s.origin='Factory order' ORDER BY c.id"""))
    seen = existing_pairs(db)
    counts = Counter()
    photos = Counter()
    with db:
        for brand, path, digest, item in captures(args.manifest, args.conflicts):
            product = prepare(brand, item)
            prefix = TYPES.get(normalize(product))
            number = tidy(item["article"])
            if not prefix or not number or normalize(item.get("brand", brand)) != normalize(brand):
                continue
            position = tidy(item["criteria"].get("Fitting Position"))
            matcher = utility_matches if brand == "Miessler Automotive" else matching_articles
            matches = matcher(item, prefix, position, index, positions)
            for code, refs in sorted(matches.items()):
                key = compact(brand), compact(number), code
                if key in seen:
                    continue
                seen.add(key)
                counts[brand, code[:3]] += 1
                if args.dry_run:
                    continue
                source = add_source(db, brand + " catalog", path.relative_to(ROOT).as_posix(), digest)
                raw = {k: item[k] for k in ("oe_numbers", "utility_numbers", "source_url",
                       "image", "images", "description") if k in item}
                raw.update(article=number, product_type=product, fitting_position=position,
                           matched_oe=[dict(brand=b, number=n, basis=m) for b,n,m in sorted(refs)])
                root = ROOT / "data-collection" / brand
                if brand == "FEBI":
                    root /= "results"
                photos[brand] += add_article(db, code, source, f"Article {number}", raw, item,
                                            brand, number, product, position, image_root=root)
    print("Matched pairs", counts, "Photo links", photos)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("conflicts", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--db", type=Path, default=DATABASE)
    args = parser.parse_args()
    with closing(connect(args.db, read_only=args.dry_run)) as db:
        load(db, args)

