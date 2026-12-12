import argparse
import json
import re
import sys
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collection_run import CollectionRun, has_content, webp_bytes, write_atomic


ROOT = Path(__file__).resolve().parent
CATALOGUE = "https://www.aic-germany.de/en/product-catalogue"
RESULT_RANGE = re.compile(r"Results\s+(\d+)\s*-\s*(\d+)\s+of\s+(\d+)")
IMAGE_SUFFIXES = {".avif", ".gif", ".jpeg", ".jpg", ".png", ".webp"}


def element_text(element):
    return " ".join(element.get_text(" ", strip=True).split())


def detail_url(href):
    url = urljoin(CATALOGUE, href)
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc not in {"www.aic-germany.de", "aic-germany.de"}
        or not re.fullmatch(r"/en/product-catalogue/\d+", parsed.path)
    ):
        raise ValueError(f"Expected an AIC product detail link, got {url}")
    return urljoin(CATALOGUE, parsed.path)


def parse_search_page(html):
    page = BeautifulSoup(html, "html.parser")
    form = page.select_one("form.aic-catalog")
    if form is None:
        raise ValueError("AIC catalogue search form was missing")

    products = []
    for card in form.select(".aic-list-item .aic-data"):
        link = card.select_one("strong a[href]")
        number = next(
            (line.removeprefix("Article number:").strip()
             for line in card.stripped_strings if line.startswith("Article number:")),
            "",
        )
        if link is None or not number:
            raise ValueError("AIC result is missing its article number or product link")
        products.append((number, detail_url(link["href"])))

    result_range = form.find(string=RESULT_RANGE)
    if result_range is None:
        if not products and form.find(string=re.compile(r"^\s*No records found\.\s*$")):
            return [], None
        raise ValueError("AIC result count was missing")

    first, last, total = map(int, RESULT_RANGE.search(result_range).groups())
    if first < 1 or last < first or last > total or len(products) != last - first + 1:
        raise ValueError("AIC result count did not match the product cards")
    return products, (first, last, total)


def table_rows(table, columns, headers=None):
    if table is None:
        return []
    if headers is not None:
        actual = tuple(element_text(cell) for cell in table.select("thead th"))
        if actual != headers:
            raise ValueError(f"Unexpected AIC table headers: {actual}")

    rows = []
    for row in table.select("tr"):
        cells = row.find_all("td", recursive=False)
        if cells:
            if len(cells) != len(columns):
                raise ValueError(f"Unexpected AIC table row: {element_text(row)}")
            rows.append(dict(zip(columns, map(element_text, cells))))
    return rows


def is_placeholder(url):
    return urlsplit(url).path.lower() == "/images/catalog/platzhalter.png"


def parse_product(html, source_url):
    page = BeautifulSoup(html, "html.parser")
    product = page.select_one(".aic-catalog.catalog-item")
    if product is None:
        raise ValueError(f"AIC product detail was missing at {source_url}")
    title = product.select_one(".headline h1")
    number = product.select_one(".uk-width-2-3\\@m > [uk-grid] > div > strong")
    if title is None or number is None or not element_text(title) or not element_text(number):
        raise ValueError(f"AIC product name or article number was missing at {source_url}")

    return {
        "article_number": element_text(number),
        "name": element_text(title),
        "source_url": source_url,
        "specifications": table_rows(product.select_one("table.aic-table"), ("name", "value")),
        "oe_references": table_rows(
            product.select_one("#oedata"),
            ("manufacturer", "number"),
            ("Manufacturer", "Comparison number"),
        ),
        "applications": table_rows(
            product.select_one("#vehiclesdata"),
            ("manufacturer", "model", "engine_code", "built_from", "built_to", "k_type", "kw"),
            ("Manufacturer", "Model", "Motorcode", "Built from", "to", "K-type", "KW"),
        ),
        "image_urls": list(dict.fromkeys(
            urljoin(source_url, img["src"]) for img in product.select(".aic_imagecont img[src]")
            if not is_placeholder(img["src"])
        )),
    }


class CatalogueClient:
    def __init__(self, session):
        self.session = session
        self.session.headers["User-Agent"] = "GS-AIC-Catalogue-Parser/1.0"
        self.next_request = 0

    def request(self, url, params=None):
        sleep(max(0, self.next_request - monotonic()))
        try:
            response = self.session.get(url, params=params, timeout=30)
        finally:
            self.next_request = monotonic() + 1
        response.raise_for_status()
        return response

    def get(self, url, params=None):
        return self.request(url, params).content

    def get_image(self, url):
        response = self.request(url)
        content_type = response.headers.get("Content-Type", "").lower()
        if not content_type.startswith("image/") or not response.content:
            raise ValueError(f"AIC image response contained {content_type or 'no content type'}")
        return response.content

    def search(self, query, limit):
        offset = 0
        seen = set()
        while True:
            html = self.get(CATALOGUE, params={"oe": query, "start": offset})
            products, result_range = parse_search_page(html)
            if result_range is None and not offset:
                return
            if result_range is None or result_range[0] != offset + 1:
                raise ValueError(f"AIC returned an unexpected page for {query!r} at offset {offset}")

            for number, url in products:
                if url in seen:
                    raise ValueError(f"AIC returned a repeated detail URL for {query!r}: {url}")
                seen.add(url)
                yield number, url
                if limit is not None and len(seen) == limit:
                    return

            _, offset, total = result_range
            if offset == total:
                return


def article_stem(number, url):
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", number):
        return number
    return f"~{urlsplit(url).path.rsplit('/', 1)[-1]}"


def image_path(stem, url):
    suffix = Path(urlsplit(url).path).suffix.lower()
    fingerprint = sha256(url.encode("utf-8")).hexdigest()[:16]
    return Path("images") / stem / f"{fingerprint}{suffix if suffix in IMAGE_SUFFIXES else '.img'}"


def image_records(stem, product, output):
    records = []
    for url in product["image_urls"]:
        if is_placeholder(url):
            continue
        original = image_path(stem, url)
        path = original.with_suffix(".webp")
        if not has_content(output / path) and has_content(output / original):
            path = original
        records.append({"url": url, "path": path.as_posix()})
    return records


def has_image(output, record):
    path = output / record["path"]
    return path.is_file() and path.stat().st_size > 0


def read_saved_article(output, stem, number, url):
    path = output / "pages" / f"{stem}.json"
    try:
        product = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(product, dict) or product.get("article_number") != number or product.get("source_url") != url:
            return None
        if not product.get("name") or not all(
            isinstance(product.get(key), list)
            for key in ("specifications", "oe_references", "applications", "image_urls")
        ):
            return None
        if not all(isinstance(url, str) for url in product["image_urls"]):
            return None
        if not path.with_suffix(".html").stat().st_size:
            return None
    except (OSError, ValueError):
        return None
    return product


def save_article_json(output, stem, product):
    data = json.dumps(product, ensure_ascii=False, indent=4) + "\n"
    write_atomic(output / "pages" / f"{stem}.json", data.encode("utf-8"))


def save_article(output, stem, product, html):
    write_atomic(output / "pages" / f"{stem}.html", html)
    save_article_json(output, stem, product)


def collect_article(client, output, number, url, run):
    stem = article_stem(number, url)
    product = read_saved_article(output, stem, number, url)
    if product is None:
        run.note(f"  {number} reading article")
        html = client.get(url)
        product = parse_product(html, url)
        if product["article_number"] != number:
            raise ValueError(f"AIC detail showed article {product['article_number']}")
        product["images"] = []
        save_article(output, stem, product, html)
        reused = False
    else:
        reused = True

    def report_error(image, error):
        return run.failure(error, context=f"downloading photo for article {number} at {image['url']}")

    errors = save_product_photos(client, output, stem, product, report_error)
    if reused and not errors:
        return product, True, []
    run.note(
        f"  {number} saved with {len(product['specifications'])} specifications, "
        f"{len(product['oe_references'])} OE references, {len(product['applications'])} applications, "
        f"and {len(product['images'])}/{len(product['image_urls'])} photos"
    )
    return product, reused, errors


def save_product_photos(client, output, stem, product, on_error):
    original_urls = product["image_urls"]
    expected_images = image_records(stem, product, output)
    product["image_urls"] = [image["url"] for image in expected_images]
    available_images = []
    errors = []
    for image in expected_images:
        try:
            if not has_image(output, image):
                write_atomic(output / image["path"], webp_bytes(BytesIO(client.get_image(image["url"]))))
        except (OSError, ValueError, requests.RequestException) as error:
            errors.append(on_error(image, error))
            continue
        available_images.append(image)
    if product.get("images") != available_images or original_urls != product["image_urls"]:
        product["images"] = available_images
        save_article_json(output, stem, product)
    return errors


def collect(client, queries, limit, output, run):
    emitted = set()
    for query in queries:
        run.begin(query)
        found = saved = reused = 0
        errors = []
        try:
            for expected_number, url in client.search(query, limit):
                found += 1
                try:
                    product, existing, image_errors = collect_article(client, output, expected_number, url, run)
                except (OSError, ValueError, requests.RequestException) as error:
                    errors.append(run.failure(error, context=f"reading article {expected_number} at {url}"))
                    continue
                reused += existing
                saved += not existing
                errors.extend(image_errors)
                if url not in emitted:
                    emitted.add(url)
                    yield product
        except (ValueError, requests.RequestException) as error:
            errors.append(run.failure(error, context="reading search results"))
        status = "matched" if found else "no_match"
        detail = ""
        if errors:
            status = "failed"
            detail = f"{len(errors)} error(s). First error: {errors[0]}"
        run.record(status, articles=saved, articles_skipped=reused, detail=detail)


def main():
    parser = argparse.ArgumentParser(description="Save AIC article data and export UTF-8 JSON Lines.")
    parser.add_argument("query", nargs="*", help="AIC article number or OE number to look up")
    parser.add_argument("--oems", type=Path, help="UTF-8 text file with one OE number per line")
    parser.add_argument("--limit", type=int, help="maximum number of results per lookup")
    parser.add_argument("--output", type=Path, default=ROOT, help="directory for pages, images and diagnostics")
    parser.add_argument("--html", type=Path, help="parse one saved product detail page offline")
    parser.add_argument("--source-url", help="original AIC detail URL for the saved HTML")
    args = parser.parse_args()
    if args.html:
        if args.query or args.oems or not args.source_url or args.limit is not None:
            parser.error("--html requires --source-url and takes no search arguments")
    elif args.source_url or bool(args.query) == bool(args.oems):
        parser.error("provide queries, --oems, or --html with --source-url")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")

    try:
        failed = False
        if args.html:
            with CollectionRun(args.output / "results", "AIC", [str(args.html)], unit="capture") as run:
                run.begin(str(args.html))
                url = detail_url(args.source_url)
                html = args.html.read_bytes()
                product = parse_product(html, url)
                stem = article_stem(product["article_number"], url)
                product["images"] = [
                    record for record in image_records(stem, product, args.output) if has_image(args.output, record)
                ]
                save_article(args.output, stem, product, html)
                write_json_line(product)
                run.record("matched", articles=1)
        else:
            queries = args.query
            duplicates = 0
            if args.oems:
                unique = {}
                for line in args.oems.read_text(encoding="utf-8-sig").splitlines():
                    if query := line.strip():
                        key = "".join(query.upper().split())
                        duplicates += key in unique
                        unique.setdefault(key, query)
                queries = list(unique.values())
            if not queries or any(not query.strip() for query in queries):
                raise ValueError("Provide at least one nonempty OE or article number")
            with CollectionRun(args.output / "results", "AIC", queries, duplicates=duplicates, unit="query") as run:
                with requests.Session() as session:
                    for product in collect(CatalogueClient(session), queries, args.limit, args.output, run):
                        write_json_line(product)
                failed = bool(run.counts["failed"])
    except (OSError, ValueError, requests.RequestException) as error:
        parser.exit(1, f"AIC parser: {error}\n")
    return int(failed)


def write_json_line(product):
    line = json.dumps(product, ensure_ascii=False) + "\n"
    sys.stdout.buffer.write(line.encode("utf-8"))
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    sys.exit(main())
