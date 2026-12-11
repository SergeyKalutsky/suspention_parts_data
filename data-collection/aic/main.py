import argparse
import json
import re
import sys
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup


CATALOGUE = "https://www.aic-germany.de/en/product-catalogue"
RESULT_RANGE = re.compile(r"Results\s+(\d+)\s*-\s*(\d+)\s+of\s+(\d+)")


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
        )),
    }


class CatalogueClient:
    def __init__(self, session):
        self.session = session
        self.session.headers["User-Agent"] = "GS-AIC-Catalogue-Parser/1.0"
        self.next_request = 0

    def get(self, url, params=None):
        sleep(max(0, self.next_request - monotonic()))
        response = self.session.get(url, params=params, timeout=30)
        self.next_request = monotonic() + 1
        response.raise_for_status()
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


def collect(client, queries, limit):
    products = {}
    for query in queries:
        matched = False
        for expected_number, url in client.search(query, limit):
            matched = True
            if url not in products:
                products[url] = parse_product(client.get(url), url)
            actual_number = products[url]["article_number"]
            if actual_number != expected_number:
                raise ValueError(
                    f"AIC search listed {expected_number}, but {url} showed {actual_number}"
                )
        if not matched:
            print(f"No AIC results for {query!r}", file=sys.stderr)
    return products.values()


def main():
    parser = argparse.ArgumentParser(description="Export AIC product details as UTF-8 JSON Lines.")
    parser.add_argument("query", nargs="*", help="AIC article number or OE number to look up")
    parser.add_argument("--oems", type=Path, help="UTF-8 text file with one OE number per line")
    parser.add_argument("--limit", type=int, help="maximum number of results per lookup")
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
        if args.html:
            products = [parse_product(args.html.read_bytes(), detail_url(args.source_url))]
        else:
            queries = args.query
            if args.oems:
                unique = {}
                for line in args.oems.read_text(encoding="utf-8-sig").splitlines():
                    if query := line.strip():
                        unique.setdefault("".join(query.upper().split()), query)
                queries = list(unique.values())
            if not queries or any(not query.strip() for query in queries):
                raise ValueError("Provide at least one nonempty OE or article number")
            with requests.Session() as session:
                products = collect(CatalogueClient(session), queries, args.limit)
        for product in products:
            line = json.dumps(product, ensure_ascii=False) + "\n"
            sys.stdout.buffer.write(line.encode("utf-8"))
    except (OSError, ValueError, requests.RequestException) as error:
        parser.exit(1, f"AIC parser: {error}\n")


if __name__ == "__main__":
    main()
