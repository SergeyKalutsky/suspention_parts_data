"""Export the visible rows of a TecDoc screenshot or overlapping screenshots."""

import argparse
import csv
import itertools
import json
import os
import re
from pathlib import Path

from parse import cell, join_pages, read_frames, region


LATIN_LOOKALIKES = str.maketrans("АВСЕНІКМОРТХУ", "ABCEHIKMOPTXY")


def latin_text(text):
    return text.translate(LATIN_LOOKALIKES)


def vehicle_text(text):
    text = latin_text(text).rstrip(".")
    return (text.replace("($211)", "(S211)").replace("(5211)", "(S211)")
            .replace("211*", "211.").replace("CDl", "CDI").replace("CGl", "CGI")
            .replace("ModeI", "Model").replace("EQASS ", "E-CLASS "))


def choose_vehicle(full, crop, alternate):
    readings = tuple(map(vehicle_text, (full, crop, alternate)))
    # A model identifier can survive in the crop when the full frame loses the
    # end of an underlined vehicle name. Keep a single-engine reading flagged.
    best = max(readings, key=lambda value: (
        bool(value) and value.count("(") == value.count(")"),
        bool(re.search(r"\([^()]*\d[^()]*\)$", value)),
        readings.count(value), len(value.split()),
    ))
    uncertain = (not re.search(r"\([^()]*\d[^()]*\)$", best)
                 or best.count("(") != best.count(")") or readings.count(best) < 2)
    return best, uncertain


def centers(frame, left, right, top, bottom, language="en-US"):
    previous = -100
    for y in sorted(word["y"] for word in frame[language]
                    if left <= word["x"] < right and top <= word["y"] < bottom):
        if y - previous > 10:
            yield y
        previous = y


def oe_rows(frame):
    start = 356 if "Оригинальная информация" in region(frame, "ru", 40, 500, 265, 310) else 30
    for y in centers(frame, 50, 815, start, 1040):
        maker = cell(frame, "en-US", 45, 815, y)
        number = cell(frame, "en-US", 850, 1290, y)
        localized = latin_text(cell(frame, "ru", 850, 1290, y))
        if not number and not localized:
            continue
        yield dict(manufacturer=maker, oe_number=number or localized,
                   ocr_alternative=localized, needs_review=number != localized)


def technical_rows(frame):
    if "Детальная информация" not in region(frame, "ru", 40, 590, 260, 310):
        return
    for y in centers(frame, 190, 590, 350, 1038, language="ru"):
        label = cell(frame, "ru", 190, 590, y)
        if label == "Критерии":
            continue
        value_ru = cell(frame, "ru", 600, 1840, y)
        value_en = cell(frame, "en-US", 600, 1840, y)
        yield dict(field=label, value=value_ru or value_en, needs_review=not value_ru)


def fitment_rows(frame):
    heading = region(frame, "ru", 35, 665, 327, 358)
    start = 366 if "Транспортное средство" in heading else 30
    columns = [(35, 665), (675, 909), (910, 1045), (1045, 1175), (1175, 1308), (1308, 1580)]
    for y in centers(frame, 680, 901, start, 1041):
        vehicle, dates, kw, hp, cc, engines = [
            cell(frame, "en-US", left, right, y) for left, right in columns
        ]
        if not re.search(r"\d{4}[./]\d{2}", dates) or not any(s.isdecimal() for s in (kw, hp, cc)):
            continue
        alternate = cell(frame, "ru", 35, 665, y)
        crop = cell(frame, "link_crop", 35, 665, y)
        vehicle, uncertain = choose_vehicle(vehicle, crop, alternate)
        body = cell(frame, "ru", 1580, 1840, y)
        yield dict(vehicle=vehicle or alternate, production_period=dates, kw=kw, hp=hp,
                   displacement_cc=cc, engine_codes=engines.replace("0M ", "OM "),
                   body_type=body, ocr_vehicle_alternative=alternate, ocr_vehicle_crop=crop,
                   needs_review=uncertain or not body)


def row_bands(gutter):
    """Find complete alternating cards, ignoring thin border and JPEG artifacts."""
    y = 0
    for color, scanlines in itertools.groupby(gutter):
        bottom = y + sum(1 for _ in scanlines)
        if color and bottom - y >= 62 and bottom < len(gutter):
            yield y, bottom
        y = bottom


def analogue_rows(frame):
    tabs = list(centers(frame, 1050, 1140, 40, 250, language="ru"))
    tab_y = next((y for y in tabs if cell(frame, "ru", 1050, 1140, y).startswith("Ана")), None)
    diagram = region(frame, "ru", 50, 245, 80, 1040)
    if tab_y is None or not any(word in diagram for word in ("установки", "амортизатора", "подвески", "артикулов")):
        return
    for top, bottom in row_bands(frame["row_gutter"]):
        if top <= tab_y + 24:
            continue
        brand = cell(frame, "en-US", 607, 1840, top + 20)
        brand_ru = cell(frame, "ru", 607, 1840, top + 20)
        description = cell(frame, "ru", 607, 1840, top + 44)
        if not (brand or brand_ru) or not re.search("[А-Яа-яЁё]", description):
            continue
        readings = [region(frame, lang, 430, 599, top, bottom).replace(" ", "")
                    for lang in ("en-US", "link_crop", "ru")]
        full, crop, alternative = readings
        comparable = [latin_text(value).upper() for value in readings]
        number = max((value for value in comparable if value), key=comparable.count, default="")
        yield dict(brand=brand or brand_ru, article_number=number,
                   description=description,
                   criteria=region(frame, "ru", 607, 1840, top + 56, bottom),
                   ocr_article_full=full, ocr_article_crop=crop, ocr_article_alternative=alternative,
                   needs_review=not number or comparable.count(number) < 2 or not brand)


READERS = {"oe": oe_rows, "technical": technical_rows, "fitment": fitment_rows, "analogues": analogue_rows}
KEY_FIELDS = {
    "oe": ("manufacturer", "oe_number"),
    "fitment": ("production_period", "kw", "hp", "displacement_cc", "engine_codes", "body_type"),
    "analogues": ("brand", "article_number"),
}


def extract(tab, frames):
    pages = []
    for name, frame in frames.items():
        rows = [dict(row, source=f"{name}.jpeg") for row in READERS[tab](frame)]
        if not rows:
            raise ValueError(f"{name}.jpeg has no readable {tab} rows. Check the visible tab and layout.")
        pages.append(rows)
    return merge_pages(tab, pages)


def merge_pages(tab, pages):
    if len(pages) == 1:
        return pages[0]
    if tab == "technical":
        raise ValueError("Export each technical screen separately.")
    fields = KEY_FIELDS[tab]

    def key(row):
        return tuple(row[field] for field in fields)

    def prefer_readable(earlier, later):
        return min((earlier, later), key=lambda row: row["needs_review"])

    return join_pages(pages, key, prefer_readable)


def csv_cell(value):
    # Keep formula-like catalog text literal when a CSV is opened in a spreadsheet.
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def export_rows(tab, rows, out, *, article=None, brand=None, capture_dir=None):
    out.parent.mkdir(parents=True, exist_ok=True)
    records = []
    for row in rows:
        record = dict(row)
        if brand:
            record = dict(selected_brand=brand, **record)
        if article:
            record = dict(selected_article=article, **record)
        if capture_dir:
            record["source"] = os.path.relpath(capture_dir / record["source"], out.parent)
        records.append(record)
    json_output = out.with_name(out.name + ".json")
    csv_output = out.with_name(out.name + ".csv")
    data = dict(tab=tab, scope="visible_rows", article=article, rows=records)
    if brand:
        data["brand"] = brand
    with csv_output.with_suffix(".csv.tmp").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=records[0].keys())
        writer.writeheader()
        writer.writerows({key: csv_cell(value) for key, value in row.items()} for row in records)
    json_output.with_suffix(".json.tmp").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    csv_output.with_suffix(".csv.tmp").replace(csv_output)
    json_output.with_suffix(".json.tmp").replace(json_output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tab", choices=READERS)
    parser.add_argument("captures", type=Path, nargs="+", help="JPEGs in top-to-bottom order")
    parser.add_argument("--out", type=Path, required=True, help="Output base name for CSV and JSON")
    parser.add_argument("--article", help="Optional article identifier for the exported rows")
    args = parser.parse_args()
    captures = [path.resolve() for path in args.captures]
    if not all(path.is_file() and path.suffix == ".jpeg" and path.parent == captures[0].parent
               for path in captures):
        parser.error("Provide existing .jpeg files in the same directory.")
    names = [path.stem for path in captures]
    if len(set(names)) != len(names):
        parser.error("Provide each screenshot only once.")
    frames = read_frames(captures[0].parent, names, args.tab)
    try:
        rows = extract(args.tab, {name: frames[name] for name in names})
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    export_rows(args.tab, rows, args.out, article=args.article, capture_dir=captures[0].parent)
    print(f"{args.tab}: {len(rows)} visible rows, {sum(row['needs_review'] for row in rows)} flagged for review")


if __name__ == "__main__":
    main()
