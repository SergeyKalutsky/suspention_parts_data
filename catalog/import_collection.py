"""Load moved supplier captures using their transfer manifest and conflict directory."""
import argparse
from collections import defaultdict
from contextlib import closing
import csv
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath

from catalog import ROOT, DATABASE, compact, connect
from specialists import PART_TYPES, compatible_position, detail_type

TYPES = PART_TYPES | {
    "air spring strut": "SHS", "suspension strut, air suspension": "SHS",
    "air spring": "SHA", "compressor for air suspension": "ASC",
    "valve, compressed-air": "AVB", "multiport valve": "AVB", "valve, compressed-air system": "AVB",
}
MAKES = {"MERCE": "Mercedes Benz", "PORSC": "Porsche", "JAGUA": "Jaguar"}
FOLDERS = {"sachs/results": "SACHS", "bilstein/results": "Bilstein", "aic/pages": "AIC", "arnott/pages": "Arnott",
           "febi/results": "FEBI", "miessler automotive/pages": "Miessler Automotive",
           "miessler automotive/results": "Miessler Automotive"}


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
            rows = record["articles"] if rel.parent.name.lower() == "results" else [record]
            for article in rows:
                yield brand, path, row["SHA256"].lower(), article


def prepare(brand, item):
    if brand == "SACHS":
        item["vehicles"] = [{"vehicle": " ".join(row)} for row in item.get("vehicles", [])]
        return item.get("description", "").strip()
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
        if not key or not any(c.isdigit() for c in key):
            continue
        codes = [code for code in index.get(key, {}) if code.startswith(prefix)
                 and compatible_position(position, positions.get(code, ""))]
        for code in codes:
            matches[code].add((key, "", number, "utility number matches compatible OE"))
    return matches


def load(db, args):
    from matching import refresh
    refresh(db, captures(args.manifest, args.conflicts), args.gs_code, args.dry_run)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("conflicts", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--gs-code", help="Limit new candidates to this GS article")
    parser.add_argument("--db", type=Path, default=DATABASE)
    args = parser.parse_args()
    with closing(connect(args.db)) as db:
        load(db, args)

