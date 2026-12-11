"""Extract the TRUCKTEC benchmark from the supplied remote-screen captures."""

import argparse
import json
import re
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parent
OEM = "2113209313"
ARTICLE = "02.30.175"


def read_frames(captures, names=None, focus=None):
    script = (ROOT / "read-ocr.ps1").read_text(encoding="utf-8")
    # Pass a literal PowerShell argument, even if the capture path has apostrophes.
    directory = str(captures.resolve()).replace("'", "''")
    command = f"& {{\n{script}\n}} -CaptureDirectory '{directory}'"
    if names:
        literals = ["'" + name.replace("'", "''") + "'" for name in names]
        command += " -Names @(" + ",".join(literals) + ")"
    if focus in ("fitment", "analogues"):
        command += f" -Focus '{focus}'"
    process = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        encoding="utf-8",
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if process.returncode:
        raise RuntimeError(f"Windows OCR failed: {process.stderr.strip()}")
    return json.loads(process.stdout)


def region(frame, language, left, right, top, bottom):
    words = sorted(
        (word for word in frame[language]
         if left <= word["x"] < right and top <= word["y"] < bottom),
        key=lambda word: word["y"],
    )
    lines = []
    for word in words:
        if not lines or word["y"] - lines[-1][0]["y"] > 8:
            lines.append([])
        lines[-1].append(word)
    return " ".join(
        word["text"] for line in lines for word in sorted(line, key=lambda word: word["x"])
    )


def cell(frame, language, left, right, center):
    return region(frame, language, left, right, center - 10, center + 10)


def read_oe(frame):
    rows = []
    for y in range(378, 604, 45):
        maker = cell(frame, "en-US", 45, 815, y)
        number = cell(frame, "en-US", 850, 970, y)
        normalized = number.replace(" ", "")
        if maker != "MERCEDES-BENZ" or not re.fullmatch(r"A?\d{10}", normalized):
            raise ValueError(f"Unexpected OE row at y={y}: {maker!r} {number!r}")
        rows.append(dict(manufacturer=maker, number=number, number_normalized=normalized,
                         source="oe.jpeg"))
    return rows


def read_technical(frame):
    values = {y: cell(frame, language, 599, 900, y)
              for y, language in [(369, "ru"), (397, "en-US"), (482, "en-US"), (512, "ru")]}
    if values[397] != ARTICLE:
        raise ValueError(f"Technical capture shows article {values[397]!r}")
    return [
        dict(name=cell(frame, "ru", 190, 590, y), value=value, source="technical.jpeg")
        for y, value in values.items()
    ]


def fitment_page(name, frame, top):
    columns = [(35, 665), (675, 909), (910, 1045), (1045, 1175), (1175, 1308), (1308, 1580)]
    anchors = sorted(
        (word["y"] for word in frame["en-US"]
         if 920 < word["x"] < 980 and top < word["y"] < 1041),
    )
    for y in anchors:
        model, dates, kw, hp, cc, engines = [
            cell(frame, "en-US", left, right, y) for left, right in columns
        ]
        if not re.fullmatch(r"\d{4}\.\d{2}-\d{4}\.\d{2}", dates):
            raise ValueError(f"Invalid production dates on {name} at y={y}: {dates!r}")
        production_from, production_to = dates.split("-")
        yield dict(
            vehicle=model.rstrip(".").replace("($211)", "(S211)").replace("211*", "211."),
            production_from=production_from,
            production_to=production_to,
            kw=int(kw),
            hp=int(hp),
            displacement_cc=int(cc),
            engine_codes=[code.strip().replace("0M ", "OM ") for code in engines.split(",")],
            body_type=cell(frame, "ru", 1580, 1840, y),
            source=f"{name}.jpeg",
            ocr_vehicle_alternative=cell(frame, "ru", 35, 665, y),
        )


def join_pages(pages, key, merge_overlap=None):
    combined = list(pages[0])
    for page in pages[1:]:
        existing = [key(row) for row in combined]
        incoming = [key(row) for row in page]
        overlaps = [
            count for count in range(2, min(len(combined), len(page)) + 1)
            if existing[-count:] == incoming[:count]
        ]
        if len(overlaps) != 1:
            raise ValueError("Adjacent frames have missing or ambiguous row overlap")
        count = overlaps[0]
        if merge_overlap:
            combined[-count:] = [
                merge_overlap(earlier, later) for earlier, later in zip(combined[-count:], page[:count])
            ]
        combined.extend(page[count:])
    return combined


def fitment_key(row):
    return (row["production_from"], row["production_to"],
            row["kw"], row["hp"], row["displacement_cc"], tuple(row["engine_codes"]),
            row["body_type"])


def best_vehicle_text(earlier, later):
    # Underlined labels occasionally vanish in one frame's OCR result.
    return max((earlier, later), key=lambda row: len(row["vehicle"]))


def analog_page(name, frame, boundaries):
    for top, bottom in zip(boundaries, boundaries[1:]):
        number = region(frame, "en-US", 430, 599, top, bottom).replace(" ", "")
        number_ru = region(frame, "ru", 430, 599, top, bottom).replace(" ", "")
        brand = cell(frame, "en-US", 607, 1840, top + 22)
        brand_ru = cell(frame, "ru", 607, 1840, top + 22)
        description = cell(frame, "ru", 607, 1840, top + 46)
        yield dict(
            brand=brand or brand_ru,
            article_number=number or number_ru,
            description=description,
            criteria=region(frame, "ru", 607, 1840, top + 58, bottom - 4),
            source=f"{name}.jpeg",
            ocr_article_alternative=number_ru,
        )


def apply_review(rows, changes):
    for position, fields in changes.items():
        row = rows[int(position) - 1]
        for field, change in fields.items():
            if row[field] != change["ocr"]:
                raise ValueError(f"Review mismatch on row {position}, {field}: {row[field]!r}")
            row.setdefault("reviewed_ocr", {})[field] = row[field]
            row[field] = change["value"]


def extract(frames, review):
    oe = read_oe(frames["oe"])
    tech = read_technical(frames["technical"])
    fitment = join_pages(
        [list(fitment_page(name, frames[name], top))
         for name, top in [("fitment-01", 370), ("fitment-02", 30), ("fitment-03", 30)]],
        fitment_key, best_vehicle_text,
    )
    analogue_frames = {
        "analog-01": [381, 474, 567, 684, 778, 871, 988],
        "analog-04": [148, 241, 358, 451, 568, 685, 802, 919, 1036],
    }
    analogues = join_pages(
        [list(analog_page(name, frames[name], bounds)) for name, bounds in analogue_frames.items()],
        lambda row: row["article_number"],
    )
    if (len(oe), len(fitment), len(tech), len(analogues)) != (6, 44, 4, 12):
        raise ValueError("Extracted counts differ from the live-screen benchmark")
    if {row["number_normalized"] for row in oe} != {
        prefix + number
        for prefix in ("", "A")
        for number in ("2113205513", "2113206113", OEM)
    }:
        raise ValueError("Extracted OE numbers differ from the live-screen benchmark")
    apply_review(tech, review["technical"])
    apply_review(fitment, review["applications"])
    apply_review(analogues, review["analogues"])
    if review["applications"]:
        for row in fitment:
            if not re.search(r"\(211\.\d{3}\)$", row["vehicle"]) or row["body_type"] not in ("седан", "универсал"):
                raise ValueError(f"Invalid reviewed application: {row}")
        if any(not re.fullmatch(r"[A-Z0-9.-]+", row["article_number"]) for row in analogues):
            raise ValueError("A reviewed analogue identifier contains unexpected characters")
    return dict(
        search_oe=OEM, brand="TRUCKTEC AUTOMOTIVE", article_number=ARTICLE,
        extraction="reviewed_screen_ocr" if any(review.values()) else "raw_screen_ocr",
        analogue_relationship="catalog_candidate",
        oe_references=oe, technical=tech, applications=fitment, analogues=analogues,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--captures", type=Path, default=ROOT / "captures")
    parser.add_argument("--output", type=Path, default=ROOT / "2113209313.json")
    parser.add_argument("--raw", action="store_true", help="Produce unreviewed OCR for comparison")
    args = parser.parse_args()
    review = (dict(technical={}, applications={}, analogues={}) if args.raw
              else json.loads((ROOT / "review.json").read_text(encoding="utf-8")))
    result = extract(read_frames(args.captures), review)
    temporary = args.output.with_name(args.output.name + ".tmp")
    temporary.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(args.output)
    for section in ("oe_references", "technical", "applications", "analogues"):
        print(f"{section}: {len(result[section])}")


if __name__ == "__main__":
    main()
