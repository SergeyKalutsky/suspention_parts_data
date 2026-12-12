import argparse
import json
import re
import sys
from hashlib import sha256
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import parse_qs, urlencode, urlsplit

from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collection_run import ArticleStore, CollectionRun, write_json


ROOT = Path(__file__).resolve().parent
SITE = "https://partsfinder.bilsteingroup.com"
SEARCH = f"{SITE}/en/search"
HOST = urlsplit(SITE).netloc
PRODUCT_PATH = re.compile(r"/en/article/febi/(\d+)")
RESULT_RANGE = re.compile(r"([\d,]+)\s*-\s*([\d,]+)\s*/\s*([\d,]+)")


class CatalogueError(Exception):
    pass


def element_text(element):
    return " ".join(element.get_text(" ", strip=True).split())


def read_oems(path):
    oems = {}
    duplicates = 0
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        number = line.strip()
        if number:
            key = "".join(number.upper().split())
            duplicates += key in oems
            oems.setdefault(key, number)
    return oems, duplicates


def result_path(directory, key):
    stem = key if re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{0,79}", key) else "~" + sha256(key.encode()).hexdigest()
    return directory / f"oem-{stem}.json"


def completed(path, key, store):
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, UnicodeError, json.JSONDecodeError):
        return False
    if not isinstance(result, dict) or result.get("oem_key") != key:
        return False
    articles = result.get("articles")
    if not isinstance(articles, list):
        return False
    if result.get("status") == "no_match":
        return not articles
    return result.get("status") == "matched" and bool(articles) and all(
        isinstance(article, dict) and store.complete(article)
        for article in articles
    )


def parse_search_page(html):
    page = BeautifulSoup(html, "html.parser")
    empty = page.select_one("#nr-header")
    if empty and element_text(empty).casefold() == "your search got no results":
        return [], None, None

    label = page.select_one("#resultlist-searchResultsLabel")
    if label is None:
        return None
    bounds = RESULT_RANGE.fullmatch(element_text(label))
    if bounds is None:
        if ">" in element_text(label):
            raise CatalogueError(f"Search exceeded the catalogue's result count limit: {element_text(label)}")
        return None
    first, last, total = (int(value.replace(",", "")) for value in bounds.groups())
    cards = page.select("#resultlist a.detail-page-link[href]")
    if not (1 <= first <= last <= total) or len(cards) != last - first + 1:
        return None

    links = []
    for card in cards:
        url = urlsplit(card["href"])
        match = PRODUCT_PATH.fullmatch(url.path)
        if match and (url.scheme, url.netloc) == ("https", HOST):
            links.append((match[1], f"{SITE}{url.path}"))
    next_page = page.select_one('#next-page-button[aria-disabled="false"][href]')
    return links, (first, last, total), next_page["href"] if next_page else None


def parse_article(html, number, url, vehicles):
    page = BeautifulSoup(html, "html.parser")
    description = page.select_one("h1.article-description")
    article = page.select_one("h1.bg-number")
    if description is None or article is None or element_text(article) != number:
        raise CatalogueError(f"Expected FEBI article {number} at {url}")

    criteria = {}
    position = page.select_one(".article-description-container .fitting-position")
    if position is not None:
        label, _, value = element_text(position).partition(":")
        if value.strip():
            criteria[label] = value.strip()
    for row in page.select(".attributes-table tbody tr"):
        label = row.select_one("td.is-hidden-touch")
        value = row.select_one("td:not(.is-hidden-touch) > span")
        if label is None or value is None:
            raise CatalogueError(f"Unexpected attributes row for FEBI {number}")
        criteria[element_text(label)] = element_text(value)
    oe_numbers = {}
    for row in page.select(".detailpage-number-table tbody tr"):
        cells = row.find_all("td", recursive=False)
        if len(cells) != 2:
            raise CatalogueError(f"Unexpected comparison number row for FEBI {number}")
        values = (value.strip() for value in element_text(cells[1]).split("|"))
        oe_numbers.setdefault(element_text(cells[0]), []).extend(value for value in values if value)
    image_links = dict.fromkeys(
        img["src"] for img in page.select(
            '#PartDetails img[src*="/pf-article-details/"], #PartDetails img[src*="/pf-allaround-details/"]'
        )
        if img.get("alt") == number and img["src"].startswith("https://")
    )
    return {
        "article": number,
        "brand": "febi",
        "description": element_text(description),
        "source_url": url,
        "criteria": criteria,
        "oe_numbers": oe_numbers,
        "vehicles": vehicles,
        "image_urls": list(image_links),
    }


class Catalogue:
    def __init__(self, browser):
        self.browser = browser
        self.wait = WebDriverWait(browser, 20)
        self.next_request = 0

    def pause(self):
        sleep(max(0, self.next_request - monotonic()))
        self.next_request = monotonic() + 5

    def open(self, url):
        self.pause()
        self.browser.get(url)
        self.wait.until(EC.presence_of_element_located((By.ID, "pf-app")))
        cookie_buttons = self.browser.find_elements(By.ID, "save-changes")
        if cookie_buttons and cookie_buttons[0].is_displayed():
            cookie_buttons[0].click()

    def find_articles(self, key):
        search_url = f"{SEARCH}?{urlencode({'t': 'n', 'q': key, 'sortby': 'rel', 'sortdir': 'asc'})}"
        next_url = search_url
        expected_first = 1
        links = {}
        while next_url:
            next_page = urlsplit(next_url)
            if (
                (next_page.scheme, next_page.netloc, next_page.path) != ("https", HOST, "/en/search")
                or parse_qs(next_page.query).get("q") != [key]
            ):
                raise CatalogueError(f"Unexpected FEBI search page: {next_url}")
            self.open(next_url)
            matches, bounds, next_url = self.wait.until(
                lambda browser: parse_search_page(browser.page_source),
                f"Search did not return recognizable results for {key}",
            )
            if bounds is None and expected_first == 1:
                break
            if bounds is None or bounds[0] != expected_first:
                raise CatalogueError(f"FEBI returned an unexpected result page for {key}")
            _, last, total = bounds
            if (last < total) != bool(next_url):
                raise CatalogueError(f"FEBI pagination did not match the result count for {key}")
            expected_first = last + 1
            links.update(matches)
        return search_url, links

    def collect_article(self, number, url):
        self.open(url)
        self.wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, "h1.article-description")))
        comparison = self.browser.find_elements(By.CSS_SELECTOR, '[data-nav-from="oex-ref"] > header')
        if comparison:
            comparison[0].click()
            self.wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ".detailpage-number-table")))
        vehicles = self.collect_vehicles()
        return parse_article(self.browser.page_source, number, url, vehicles)

    def collect_vehicles(self):
        headers = self.browser.find_elements(
            By.XPATH, "//header[strong[normalize-space(.)='Used In Vehicles']]",
        )
        if not headers:
            return []
        headers[0].click()
        trigger = (By.CSS_SELECTOR, "#detail-page-applications a.trigger")
        options = (By.CSS_SELECTOR, "#detail-page-applications .makes > span")
        table = (By.CSS_SELECTOR, "#detail-page-applications .applicationTable")
        self.wait.until(EC.element_to_be_clickable(trigger)).click()
        makes = [option.text for option in self.wait.until(EC.visibility_of_all_elements_located(options))]
        vehicles = []
        old_html = None
        for index, make in enumerate(makes):
            if index:
                self.wait.until(EC.element_to_be_clickable(trigger)).click()
            choices = self.wait.until(EC.visibility_of_all_elements_located(options))
            choice = next((option for option in choices if option.text == make), None)
            if choice is None:
                raise CatalogueError(f"FEBI vehicle manufacturer disappeared: {make}")
            self.pause()
            choice.click()

            def updated_table(browser):
                tables = browser.find_elements(*table)
                if tables:
                    html = tables[0].get_attribute("outerHTML")
                    if html != old_html:
                        return html
                return False

            old_html = self.wait.until(updated_table, f"Missing FEBI fitments for {make}")
            page = BeautifulSoup(old_html, "html.parser")
            for row in page.select("tbody tr"):
                model = row.select_one("td.model")
                variant = row.select_one("td.variant")
                if model is None or variant is None:
                    raise CatalogueError(f"Unexpected FEBI fitment row for {make}")
                vehicles.append({
                    "manufacturer": make,
                    "model": element_text(model),
                    "variant": element_text(variant),
                })
        return vehicles


def main():
    parser = argparse.ArgumentParser(description="Look up FEBI articles from a one-OEM-per-line text file.")
    parser.add_argument("--oems", type=Path, default=ROOT / "oems.txt", help="OEM list (default: beside the script)")
    parser.add_argument("--output", type=Path, default=ROOT / "results", help="directory for results and article captures")
    args = parser.parse_args()
    oems, duplicates = read_oems(args.oems)
    if not oems:
        parser.error(f"{args.oems} does not contain any OEM numbers")

    store = ArticleStore(args.output)
    pending = [(key, oem, result_path(args.output, key)) for key, oem in oems.items()]
    pending = [(key, oem, path) for key, oem, path in pending if not completed(path, key, store)]
    with CollectionRun(args.output, "FEBI", [oem for _, oem, _ in pending],
                       skipped=len(oems) - len(pending), duplicates=duplicates) as run:
        if not pending:
            return 0
        options = Options()
        options.add_argument("--headless=new")
        options.add_argument("--window-size=1440,1000")
        with webdriver.Chrome(options=options) as browser:
            browser.set_page_load_timeout(30)
            catalogue = Catalogue(browser)
            for key, oem, path in pending:
                run.begin(oem)
                try:
                    search_url, links = catalogue.find_articles(key)
                except (WebDriverException, CatalogueError) as error:
                    detail = run.failure(error, browser=browser, context="searching catalogue")
                    run.record("failed", detail=detail)
                    continue

                articles = []
                errors = []
                saved = reused = 0
                for number, url in links.items():
                    try:
                        article = store.read(number, url)
                        if article is None:
                            article = catalogue.collect_article(number, url)
                            store.save(article, browser.page_source)
                            saved += 1
                        else:
                            reused += 1
                        store.save_photos(article)
                        articles.append(article)
                    except (WebDriverException, CatalogueError, OSError, ValueError) as error:
                        errors.append(run.failure(error, browser=browser, context=f"capturing article {number} at {url}"))
                if errors:
                    run.record("failed", articles=saved, articles_skipped=reused, detail=errors[0])
                    continue
                write_json(path, {
                    "oem": oem,
                    "oem_key": key,
                    "search_url": search_url,
                    "status": "matched" if articles else "no_match",
                    "articles": articles,
                })
                run.record("matched" if articles else "no_match", articles=saved, articles_skipped=reused)
    return int(bool(run.counts["failed"]))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
    except (OSError, UnicodeError, WebDriverException) as error:
        raise SystemExit(f"FEBI parser stopped. {error}") from error
