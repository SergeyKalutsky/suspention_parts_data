"""Export product data and photos from saved Voltage catalog pages."""

import argparse
import csv
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collection_run import CollectionRun


HERE = Path(__file__).resolve().parent
SITE = "https://voltag.ru/"
CAPTURE_SUFFIXES = {".html", ".htm", ".mhtml", ".mht"}
PROVENANCE = ("source_file", "source_url")
COLUMNS = {
    "characteristics": ("voltage_article", "characteristic_code", "characteristic", "value"),
    "cross_references": ("voltage_article", "brand", "cross_article"),
    "applications": (
        "voltage_article", "vehicle", "engine", "power_hp", "year_from", "year_to",
        "application_text",
    ),
    "products": (
        "voltage_article", "product_name", "catalog_code", "data_idreff",
        "data_mid", "data_vid", "condition",
    ),
    "components": ("voltage_article", "parent_variant", "component_article", "description", "component_url"),
    "related_articles": ("voltage_article", "relationship", "related_article", "related_url"),
    "attachments": ("voltage_article", "label", "attachment_url"),
    "application_notes": ("voltage_article", "application_block"),
    "images": ("voltage_article", "role", "brand", "photo_article", "image_url", "local_path"),
    "capture_audit": ("filename_article", "voltage_article", "status", "detail"),
}
FITMENT = re.compile(
    r"(?P<vehicle>.+?)"
    r"(?:\s*\[(?P<engine>[^\]]+)\])?"
    r"(?:\s+(?P<power_hp>\d+(?:[.,]\d+)?)\s*hp)?"
    r"(?:\s+(?:Gasoline|Diesel|Hybrid|Electric))?"
    r"\s+(?P<year_from>\d{4})\s*[-–—]\s*(?P<year_to>\d{4})?"
    r"(?:\s+\D.*)?",
    re.IGNORECASE,
)


def clean(value):
    return " ".join(value.split())


def read_capture(path):
    data = path.read_bytes()
    if data.lstrip().startswith(b"<") or data.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):
        return BeautifulSoup(data, "html.parser"), "", {}

    message = BytesParser(policy=policy.default).parsebytes(data)
    if message.is_multipart() or message.get_content_type() == "text/html":
        body = message.get_body(preferencelist=("html",))
        if body is None:
            raise ValueError("archive has no HTML body")
        # Blink declares UTF-8 in the HTML when the MIME part omits its charset.
        soup = BeautifulSoup(
            body.get_payload(decode=True), "html.parser", from_encoding=body.get_content_charset()
        )
        source_url = str(message.get("Snapshot-Content-Location") or body.get("Content-Location", ""))
        images = {
            urljoin(source_url, str(part["Content-Location"])): part.get_payload(decode=True)
            for part in message.walk()
            if part.get_content_maintype() == "image" and part.get("Content-Location")
        }
        return soup, source_url, images
    return BeautifulSoup(data, "html.parser"), "", {}


def tag_text(tag):
    return clean(tag.get_text(" ", strip=True)) if tag else ""


def image_path(url):
    parsed = urlsplit(url)
    suffix = Path(parsed.path).suffix.lower()
    if parsed.scheme not in {"http", "https"} or suffix not in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif"}:
        return ""
    return f"images/{sha256(url.encode()).hexdigest()[:24]}{suffix}"


def group_images(group, article, base):
    for photo in group.select(".catalog_group_photos a[href], .catalog_group_photos img[src]"):
        url = urljoin(base, photo.get("href") or photo["src"])
        if not urlsplit(url).path.endswith("/pixel.png") and (local := image_path(url)):
            yield (article, "product", "", article, url, local)

    for row in group.select(".catalog_group_crosslist_info tr"):
        brand = tag_text(row.select_one(".mnfr"))
        variant = ""
        for photo in row.select("a.highslide[href]"):
            # Gallery entries without visible text belong to the preceding cross article.
            variant = tag_text(photo) or variant
            url = urljoin(base, photo["href"])
            if variant and (local := image_path(url)):
                yield (article, "cross_reference", brand, variant, url, local)


def table_rows(group, selector, width):
    for row in group.select(selector):
        cells = row.find_all("td", recursive=False)
        if not cells:
            continue
        values = tuple(clean(cell.get_text(" ", strip=True)) for cell in cells)
        if any(values):
            if len(values) != width:
                raise ValueError(f"{selector}: expected {width} cells, found {len(values)}")
            yield values


def application_rows(section):
    # Keep both the original text line breaks and any HTML block/BR separators.
    for element in section.select("br"):
        element.replace_with("\n")
    for element in section.select("p, li, div, tr"):
        element.insert_after("\n")
    for line in section.get_text().splitlines():
        raw = clean(line)
        if raw:
            match = FITMENT.fullmatch(raw.rstrip(";").strip())
            fields = match.groups(default="") if match else ("", "", "", "", "")
            yield (*fields, raw)


def extract(path, *, html=None):
    if html is None:
        soup, source_url, embedded = read_capture(path)
    else:
        soup, source_url, embedded = BeautifulSoup(html, "html.parser"), "", {}
    canonical = soup.select_one('link[rel="canonical"][href], meta[property="og:url"][content]')
    if not source_url and canonical:
        source_url = canonical.get("href") or canonical.get("content", "")
    base = urljoin(SITE, source_url)
    source = (str(path), source_url)
    requested = path.stem.upper()
    product_name = tag_text(soup.select_one(".page_header h1"))

    rows = {name: [] for name in COLUMNS}
    for group in soup.select(".catalog_group"):
        title = group.select_one(".catalog_group_title")
        if title is None:
            continue
        # Voltage nests the condition badge inside the article title.
        article = clean(" ".join(title.find_all(string=True, recursive=False))).upper()
        if not article:
            continue
        status = "match" if requested == article else "filename_mismatch"
        rows["capture_audit"].append((requested, article, status, "", *source))
        rows["products"].append((
            article, product_name, title.get("data-code", ""), group.get("data-idreff", ""),
            group.get("data-mid", ""), group.get("data-vid", ""),
            tag_text(group.select_one(".catalog_group_newold")), *source,
        ))
        for code, label, value in table_rows(group, ".catalog_group_params tr", 3):
            rows["characteristics"].append((article, code.removesuffix(":"), label, value, *source))
        for brand, numbers in table_rows(group, ".catalog_group_crosslist_info tr", 2):
            for number in filter(None, map(clean, numbers.split(","))):
                rows["cross_references"].append((article, brand, number, *source))
        for section in group.select(".catalog_group_application_info"):
            applications = list(application_rows(section))
            for values in applications:
                rows["applications"].append((article, *values, *source))
            if any(not entry[0] for entry in applications):
                block = "\n".join(entry[-1] for entry in applications)
                rows["application_notes"].append((article, block, *source))
        for wrapper in group.select(".catalog_group_components_wrap"):
            variant = tag_text(wrapper.select_one(".catalog_group_components_a"))
            for component in wrapper.select(".catalog_group_components_c"):
                number = component.select_one(".catalog_group_components_c_n")
                if tag_text(number):
                    link = number.select_one("a[href]")
                    description = tag_text(component.select_one(".catalog_group_components_c_d"))
                    rows["components"].append((
                        article, variant, tag_text(number), description,
                        urljoin(base, link["href"]) if link else "", *source,
                    ))
        for relationship, selector in (
            ("used_in_aggregate", ".catalog_group_aggregates_info a[href]"),
            ("analog", ".catalog_group_replacement_info a[href]"),
        ):
            for link in group.select(selector):
                rows["related_articles"].append((
                    article, relationship, tag_text(link), urljoin(base, link["href"]), *source,
                ))
        for link in group.select(".product-files a[href]"):
            rows["attachments"].append((article, tag_text(link), urljoin(base, link["href"]), *source))
        rows["images"].extend((*photo, *source) for photo in group_images(group, article, base))

    if not rows["products"]:
        rows["capture_audit"].append((requested, "", "no_product", tag_text(soup.title), *source))
    return rows, embedded


@contextmanager
def output_lock(directory):
    """Prevent two parser runs from checking and appending the same rows."""
    lock = directory / ".voltage-export.lock"
    try:
        lock.mkdir()
    except FileExistsError as exc:
        raise ValueError(f"CSV output is locked by {lock}") from exc
    try:
        yield
    finally:
        lock.rmdir()


def write_capture_audit(directory, rows, scanned_directories):
    path = directory / "capture_audit.csv"
    header = (*COLUMNS["capture_audit"], *PROVENANCE)
    scanned_files = {Path(row[-2]) for row in rows}
    retained = []
    if path.exists() and path.stat().st_size:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            if tuple(next(reader, ())) != header:
                raise ValueError(f"unexpected CSV header in {path}")
            for row in reader:
                if len(row) != len(header):
                    raise ValueError(f"invalid CSV row ending at line {reader.line_num} in {path}")
                source = Path(row[-2])
                if source not in scanned_files and not any(
                    source.is_relative_to(folder) for folder in scanned_directories
                ):
                    retained.append(row)

    pending = path.with_suffix(".csv.part")
    try:
        with pending.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(retained)
            writer.writerows(rows)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
    print(f"{path.name}: {len(rows)} current results for scanned captures")


def append_csvs(directory, rows, scanned_directories):
    directory.mkdir(parents=True, exist_ok=True)
    plans = []
    with output_lock(directory):
        for name, columns in COLUMNS.items():
            if name == "capture_audit":
                continue
            path = directory / f"{name}.csv"
            header = (*columns, *PROVENANCE)
            key_width = len(columns)
            has_header = path.exists() and path.stat().st_size > 0
            seen = set()
            needs_newline = False
            if has_header:
                with path.open(encoding="utf-8-sig", newline="") as stream:
                    reader = csv.reader(stream, strict=True)
                    if tuple(next(reader, ())) != header:
                        raise ValueError(f"unexpected CSV header in {path}")
                    for row in reader:
                        if len(row) != len(header):
                            raise ValueError(f"invalid CSV row ending at line {reader.line_num} in {path}")
                        seen.add(tuple(row[:key_width]))
                with path.open("rb") as stream:
                    stream.seek(-1, 2)
                    needs_newline = stream.read() not in (b"\r", b"\n")

            pending = []
            for row in rows[name]:
                key = row[:key_width]
                if key not in seen:
                    seen.add(key)
                    pending.append(row)
            plans.append((path, header, has_header, needs_newline, pending))

        for path, header, has_header, needs_newline, pending in plans:
            if not has_header or pending:
                temporary = path.with_suffix(".csv.part")
                try:
                    if has_header:
                        copyfile(path, temporary)
                    with temporary.open("a" if has_header else "w", encoding="utf-8-sig", newline="") as stream:
                        writer = csv.writer(stream)
                        if not has_header:
                            writer.writerow(header)
                        elif needs_newline:
                            stream.write("\r\n")
                        writer.writerows(pending)
                    temporary.replace(path)
                finally:
                    temporary.unlink(missing_ok=True)
            print(f"{path.name}: {len(pending)} rows added")

        write_capture_audit(directory, rows["capture_audit"], scanned_directories)


def save_image(path, data):
    if not data:
        raise ValueError("empty image")
    pending = path.with_suffix(path.suffix + ".part")
    try:
        pending.write_bytes(data)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def fetch_image(url, destination):
    try:
        request = Request(url, headers={"Accept": "image/*", "Referer": SITE})
        with urlopen(request, timeout=12) as response:
            if response.headers.get_content_maintype() != "image":
                raise ValueError(f"server returned {response.headers.get_content_type()}")
            save_image(destination, response.read())
    except HTTPError as exc:
        return f"HTTP {exc.code}", False
    except (URLError, TimeoutError) as exc:
        return str(exc), True
    except (OSError, ValueError) as exc:
        return str(exc), False
    return "", False


def collect_images(directory, rows, embedded, offline):
    images = {row[4]: directory / row[5] for row in rows}
    pending = []
    saved = 0
    with output_lock(directory):
        if images:
            (directory / "images").mkdir(exist_ok=True)
        for url, path in images.items():
            if path.is_file() and path.stat().st_size:
                saved += 1
            elif embedded.get(url):
                save_image(path, embedded[url])
                saved += 1
            elif not offline and urlsplit(url).hostname in {"cdn.voltag.ru", "voltag.ru", "www.voltag.ru"}:
                pending.append((url, path))

        if pending:
            failures = []
            # A small first batch avoids scheduling every URL when the CDN is unreachable.
            with ThreadPoolExecutor(max_workers=6) as pool:
                probe = list(pool.map(lambda item: fetch_image(*item), pending[:4]))
                failures.extend((url, error) for (url, _), (error, _) in zip(pending, probe) if error)
                if all(connection_error for _, connection_error in probe):
                    print(f"Voltage image server unreachable. First error: {probe[0][0]}", file=sys.stderr)
                else:
                    for (url, _), (error, _) in zip(pending[4:], pool.map(
                        lambda item: fetch_image(*item), pending[4:]
                    )):
                        if error:
                            failures.append((url, error))
            for url, message in failures[:4]:
                print(f"{url}: {message}", file=sys.stderr)
            saved = sum(path.is_file() and path.stat().st_size > 0 for path in images.values())
    print(f"Image files available: {saved}/{len(images)}")
    return saved == len(images)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="*", type=Path, help="saved files or directories (default: pages beside script)")
    parser.add_argument("--output-dir", type=Path, default=HERE / "csv", help="destination (default: csv beside script)")
    parser.add_argument("--offline", action="store_true", help="export links and embedded photos without making requests")
    args = parser.parse_args()
    paths = []
    scanned_directories = set()
    for path in args.inputs or [HERE / "pages"]:
        if path.is_dir():
            scanned_directories.add(path.resolve())
            paths.extend(
                child for child in sorted(path.rglob("*"))
                if child.is_file() and child.suffix.lower() in CAPTURE_SUFFIXES
            )
        else:
            paths.append(path)
    if not paths:
        parser.error("no saved HTML or MHTML files found")

    rows = {name: [] for name in COLUMNS}
    embedded = {}
    paths = dict.fromkeys(path.resolve() for path in paths)
    try:
        with CollectionRun(args.output_dir, "Voltage export", map(str, paths), unit="capture") as run:
            return export_captures(args, paths, scanned_directories, rows, embedded, run)
    except (OSError, csv.Error, ValueError) as exc:
        parser.error(str(exc))


def capture_outcome(rows):
    if any(row[2] == "match" for row in rows["capture_audit"]):
        return "matched", ""
    if rows["products"]:
        return "review", "Captured a different article"
    return "unconfirmed", "Capture contained no recognizable product"


def export_captures(args, paths, scanned_directories, rows, embedded, run):
    for path in paths:
        run.begin(str(path))
        try:
            extracted, images = extract(path)
        except (OSError, ValueError) as exc:
            rows["capture_audit"].append((path.stem.upper(), "", "parse_error", str(exc), str(path), ""))
            run.record("failed", detail=run.failure(exc))
            continue
        for name in rows:
            rows[name].extend(extracted[name])
        needed = {row[4] for row in extracted["images"]}
        embedded.update((url, data) for url, data in images.items() if url in needed)
        status, detail = capture_outcome(extracted)
        run.record(status, articles=len(extracted["products"]), detail=detail)
    articles = {row[0] for row in rows["products"]}
    print(f"Read {len(paths)} captures with {len(articles)} distinct Voltage product articles")
    append_csvs(args.output_dir, rows, scanned_directories)
    complete = collect_images(args.output_dir, rows["images"], embedded, args.offline)
    parse_errors = any(row[2] == "parse_error" for row in rows["capture_audit"])
    return int(parse_errors or not articles or (not args.offline and not complete))


if __name__ == "__main__":
    sys.exit(main())
