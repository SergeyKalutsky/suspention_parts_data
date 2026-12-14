import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from time import monotonic, sleep
from urllib.parse import parse_qs, unquote_plus, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.common.exceptions import InvalidSessionIdException, NoSuchWindowException, TimeoutException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collection_run import ArticleStore, CollectionRun, write_json


ROOT = Path(__file__).resolve().parent
SITE = "https://aftermarket.zf.com"
SEARCH = f"{SITE}/de/catalog/search/"
HOME = f"{SITE}/de/catalog/"
HOST = urlsplit(SITE).netloc
RETRY_DELAYS = (5, 15)
FAILURE_LIMIT = 5
PRODUCT_PATH = re.compile(r"/(?:de|en)/catalog/products/([^/]+)/?$")
PRODUCT_LINK = 'a[href*="/catalog/products/"]'
NO_RESULTS = re.compile(
    r"keine (?:suchergebnisse|ergebnisse|produkte|treffer)\b"
    r"|(?:no (?:search results|results|products|matches)\b)"
    r"|\b0\s+(?:results|products|ergebnisse|treffer)\b", re.I,
)
BRANDS = {
    "SACHS", "LEMFÖRDER", "LEMFORDER", "TRW", "BOGE", "WABCO", "ZF", "LUCAS",
}
SECTION_LABELS = {
    "oe": re.compile(r"(?:oe|oem)[\s-]*(?:part\s+numbers?|numbers?|references?|(?:teile)?nummern?|referenzen?)"
                    r"|original(?:teile)?nummern?", re.I),
    "criteria": re.compile(r"(?:technical data|product specifications|specifications|attributes"
                           r"|technische daten|produkteigenschaften|eigenschaften|kriterien)", re.I),
    "vehicles": re.compile(r"(?:vehicles?|vehicle applications?|vehicle fitment|fitting vehicles"
                           r"|fahrzeuge|fahrzeugverwendung|fahrzeugzuordnung|verwendungsbereich)", re.I),
}


class CatalogueError(Exception):
    pass


class AccessDenied(CatalogueError):
    """The service refused access or requested a pause."""


def compact(value):
    return "".join(char for char in value.upper() if char.isalnum())


def clean(value):
    return " ".join(value.split())


def text(element):
    return clean(element.get_text(" ", strip=True))


def read_oems(path):
    numbers = {}
    duplicates = 0
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        number = line.strip()
        if number and not number.startswith("#") and (key := compact(number)):
            duplicates += key in numbers
            numbers.setdefault(key, number)
    return numbers, duplicates


def result_path(directory, key):
    stem = key if key.isascii() and len(key) <= 80 else "~" + sha256(key.encode()).hexdigest()
    return directory / f"oem-{stem}.json"


def completed(path, key, country, store):
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, UnicodeError, json.JSONDecodeError):
        return False
    if not isinstance(result, dict) or result.get("oem_key") != key or result.get("country") != country:
        return False
    articles = result.get("articles")
    if not isinstance(articles, list):
        return False
    if result.get("status") == "no_match":
        return not articles
    return result.get("status") in {"matched", "review"} and bool(articles) and all(
        isinstance(article, dict) and store.complete(article)
        for article in articles
    )


def catalogue_url(base, href):
    url = urljoin(base, href)
    parsed = urlsplit(url)
    if (parsed.scheme, parsed.netloc) != ("https", HOST):
        raise CatalogueError(f"Unexpected catalogue link: {url}")
    return url


def labelled_brand(element):
    values = [element.get(name, "") for name in ("data-brand", "alt", "title", "aria-label")]
    values.append(text(element))
    for value in values:
        label = clean(value).upper()
        if label in BRANDS:
            return label
    return None


def article_brand(html, number):
    page = BeautifulSoup(html, "html.parser")
    main = page.select_one("main") or page
    tokens = re.findall(r"[A-Z0-9]+", number.upper())
    article_pattern = r"\s*".join(map(re.escape, tokens))
    part_number = re.compile(rf"(?<!\w){article_pattern}(?!\w)", re.I)
    # Keep brand checks near the displayed article number. Navigation lists all ZF brands.
    for label in main.select("h1, h2, h3, [role=heading], span, strong"):
        label_text = text(label)
        if len(label_text) > 160 or not part_number.search(label_text):
            continue
        explicit_brand = re.match(r"^(SACHS|LEMFÖRDER|LEMFORDER|TRW|BOGE|WABCO|ZF|LUCAS)\b", label_text, re.I)
        if explicit_brand:
            return explicit_brand[1].upper()
        for scope in (label.parent, label.parent.parent):
            brands = {brand for node in scope.select("img, [data-brand], [title], span, strong")
                      if (brand := labelled_brand(node))}
            catalogue_brands = brands - {"ZF"}
            if len(catalogue_brands) == 1:
                return catalogue_brands.pop()
    if page.title:
        title = text(page.title)
        for brand in BRANDS - {"ZF"}:
            if re.search(rf"\b{brand}\b", title, re.I) and compact(number) in compact(title):
                return brand
    return None


def section_rows(html, label_pattern, target=None):
    page = BeautifulSoup(html, "html.parser")
    scope = page.find(id=target) if target else None
    if scope is None:
        for label in page.select("h2, h3, h4, h5, summary, caption, th, button, [role=tab]"):
            if not label_pattern.fullmatch(text(label).rstrip(":")):
                continue
            if label.name == "caption":
                scope = label.find_parent("table")
                break
            for container in (label.find_next_sibling(), label.parent):
                if container is None:
                    continue
                if container.name in {"table", "dl", "ul", "ol"}:
                    scope = container
                    break
                if container.select_one("tr, dt, li"):
                    scope = container
                    break
            if scope is not None:
                break
    if scope is None:
        return []
    rows = []
    for row in scope.select("tr"):
        cells = row.find_all(["th", "td"], recursive=False)
        if row.find("td", recursive=False):
            values = [text(cell) for cell in cells]
            if any(values):
                rows.append(values)
    if rows:
        return rows
    for term in scope.select("dt"):
        definition = term.find_next_sibling("dd")
        if definition:
            rows.append([text(term), text(definition)])
    return rows or [[text(item)] for item in scope.select("li") if text(item)]


def oe_references(rows):
    numbers = {}
    for row in rows:
        values = [value for value in row if value]
        if not values:
            continue
        make = values[0] if len(values) > 1 and not any(char.isdigit() for char in values[0]) else ""
        fields = values[1:] if make else values
        for field in fields:
            for value in re.split(r"\s*[|;,]\s*", field):
                if re.fullmatch(r"[A-Z0-9][A-Z0-9 .+/\-]*", value, re.I) and any(c.isdigit() for c in value):
                    references = numbers.setdefault(make, [])
                    if value not in references:
                        references.append(value)
    return numbers


class Catalogue:
    def __init__(self, browser, country):
        self.browser = browser
        self.country = country
        self.wait = WebDriverWait(browser, 20)
        self.next_request = 0

    def open(self, url):
        for attempt in range(len(RETRY_DELAYS) + 1):
            sleep(max(0, self.next_request - monotonic()))
            self.next_request = monotonic() + 2
            try:
                self.browser.get(url)
            except TimeoutException:
                if attempt == len(RETRY_DELAYS):
                    raise
                reason = "Page load timed out"
            else:
                catalogue_url(SITE, self.browser.current_url)
                status = self.browser.execute_script(
                    "return performance.getEntriesByType('navigation')[0]?.responseStatus")
                if status and 200 <= status < 400:
                    break
                reason = f"ZF HTTP {status}" if status else "No navigation response status"
                if status in (401, 403, 429):
                    raise AccessDenied(f"{reason} for {url}")
                if status not in (408, 500, 502, 503, 504) or attempt == len(RETRY_DELAYS):
                    raise CatalogueError(f"{reason} for {url}")
            delay = RETRY_DELAYS[attempt]
            print(f"{reason} for {url}. Retrying in {delay}s.", file=sys.stderr, flush=True)
            sleep(delay)
        for button in self.browser.find_elements(By.CSS_SELECTOR, "#onetrust-reject-all-handler"):
            if button.is_displayed():
                button.click()
                break

    def result_page(self):
        links = {}
        for link in self.browser.find_elements(By.CSS_SELECTOR, PRODUCT_LINK):
            if link.is_displayed() and (href := link.get_attribute("href")):
                url = catalogue_url(self.browser.current_url, href)
                if match := PRODUCT_PATH.fullmatch(urlsplit(url).path):
                    number = clean(unquote_plus(match[1]))
                    if compact(number):
                        links[url] = number
        if links:
            return links
        for message in self.browser.find_elements(By.CSS_SELECTOR, "h1, h2, h3, p, main [role=status]"):
            if message.is_displayed() and NO_RESULTS.search(clean(message.text)):
                return {"empty": None}
        return False

    def next_page(self, current_page):
        selectors = 'a[rel=next], a[aria-label], a[href*="/catalog/search/"][href*="page="]'
        for link in self.browser.find_elements(By.CSS_SELECTOR, selectors):
            if not link.is_displayed() or link.get_attribute("aria-disabled") == "true":
                continue
            href = link.get_attribute("href")
            if not href:
                continue
            parsed = urlsplit(href)
            if not parsed.path.rstrip("/").endswith("/catalog/search"):
                continue
            pages = parse_qs(parsed.query).get("page", [])
            if pages == [str(current_page + 1)]:
                return catalogue_url(self.browser.current_url, href)
        return None

    def search_form(self, oem):
        browser = self.browser
        if "/catalog/search/" in browser.current_url:
            browser.back()
            self.wait.until(lambda b: urlsplit(b.current_url).path == "/de/catalog/")
        if browser.current_url != HOME + "?country=DE":
            self.open(HOME)
            self.wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, "input[role=searchbox]")))
            if "country=DE" not in browser.current_url:
                change = (By.XPATH, "//button[normalize-space(.)='Land ändern']")
                button = self.wait.until(EC.element_to_be_clickable(change))
                for cookie in browser.find_elements(By.XPATH, "//button[normalize-space(.)='Decline all' or normalize-space(.)='Alle ablehnen']"):
                    if cookie.is_displayed():
                        cookie.click()
                        self.wait.until(EC.invisibility_of_element(cookie))
                        break
                button.click()
                selector = (By.CSS_SELECTOR, "input[placeholder*='Land zu suchen']")
                self.wait.until(EC.visibility_of_element_located(selector)).send_keys("Deutschland")
                self.wait.until(EC.element_to_be_clickable(
                    (By.XPATH, "//*[normalize-space(text())='Deutschland']"))).click()
                self.wait.until(EC.url_contains("country=DE"))
        field = self.wait.until(EC.element_to_be_clickable(
            (By.CSS_SELECTOR, "input[role=searchbox][placeholder*='OE-Nummer']")))
        sleep(max(0, self.next_request - monotonic()))
        self.next_request = monotonic() + 2
        field.send_keys(Keys.CONTROL, "a", Keys.NULL, oem, Keys.ENTER)
        self.wait.until(lambda b: parse_qs(urlsplit(b.current_url).query).get("term") == [oem])
        url = catalogue_url(SITE, browser.current_url)
        if parse_qs(urlsplit(url).query).get("country") != ["DE"]:
            raise CatalogueError("Unexpected ZF search market")
        return url

    def find_articles(self, oem):
        query = urlencode({"country": self.country, "page": 1, "sort": "relevance", "term": oem})
        form = self.country == "DE" and getattr(self, "use_form", False)
        search_url = self.search_form(oem) if form else f"{SEARCH}?{query}"
        next_url = search_url
        page = 1
        links = {}
        while next_url:
            parameters = parse_qs(urlsplit(next_url).query)
            if parameters.get("term") != [oem]:
                raise CatalogueError(f"ZF pagination changed the lookup term for {oem}")
            if not form or page != 1:
                self.open(next_url)
            found = self.wait.until(lambda _: self.result_page(), f"Unrecognized ZF search results for {oem}")
            if "empty" in found:
                if page != 1:
                    raise CatalogueError(f"Unexpected empty page {page} for {oem}")
                break
            if not (found.keys() - links.keys()):
                raise CatalogueError(f"ZF repeated search results for {oem} on page {page}")
            links.update(found)
            next_url = self.next_page(page)
            page += 1
        return search_url, links

    def read_section(self, label):
        controls = "main [role=tab], main button, main summary, main a[href^='#']"
        for element in self.browser.find_elements(By.CSS_SELECTOR, controls):
            if not element.is_displayed() or not label.fullmatch(clean(element.text).rstrip(":")):
                continue
            target = element.get_attribute("aria-controls")
            if not target:
                fragment = element.get_dom_attribute("href") or element.get_dom_attribute("data-bs-target") or ""
                target = fragment[1:] if fragment.startswith("#") else None
            if element.get_attribute("aria-selected") != "true" and element.get_attribute("aria-expanded") != "true":
                element.click()
            try:
                return WebDriverWait(self.browser, 5).until(
                    lambda browser: section_rows(browser.page_source, label, target),
                )
            except TimeoutException:
                return []
        return section_rows(self.browser.page_source, label)

    def collect_article(self, url, number):
        self.open(url)
        brand = self.wait.until(
            lambda browser: article_brand(browser.page_source, number), f"Could not identify the brand for {url}",
        )
        if brand != "SACHS":
            return None
        page = BeautifulSoup(self.browser.page_source, "html.parser")
        main = page.select_one("main") or page
        description = main.select_one("h1")
        image_urls = list(dict.fromkeys(
            urljoin(url, image["src"]) for image in main.select("img[src][alt]")
            if compact(number) in compact(image["alt"]) and urljoin(url, image["src"]).startswith("https://")
        ))
        rows = {kind: self.read_section(label) for kind, label in SECTION_LABELS.items()}
        return {
            "article": number, "brand": brand, "description": text(description) if description else "",
            "source_url": url, "oe_numbers": oe_references(rows["oe"]), "oe_reference_rows": rows["oe"],
            "criteria": {row[0]: row[1] for row in rows["criteria"] if len(row) == 2},
            "criteria_rows": rows["criteria"], "vehicles": rows["vehicles"], "image_urls": image_urls,
        }


def handle_failure(error, browser, output):
    if isinstance(error, AccessDenied):
        return "Stopped because ZF denied access or limited requests."
    if isinstance(error, (InvalidSessionIdException, NoSuchWindowException)):
        return "Chrome session ended. Unfinished lookups remain pending."
    if isinstance(error, TimeoutException):
        try:
            (output / "latest-timeout.html").write_text(browser.page_source, encoding="utf-8")
        except (OSError, WebDriverException) as capture_error:
            print(f"Could not save timeout page: {capture_error}", file=sys.stderr)
    return None


def main():
    parser = argparse.ArgumentParser(description="Look up SACHS articles for an OEM text list in the ZF catalogue.")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--oems", type=Path, default=ROOT / "oems.txt")
    inputs.add_argument("--oem", help="Test a single OE number instead of the input file")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    parser.add_argument("--visible", action="store_true", help="Show the Chrome window during collection")
    parser.add_argument("--country", default="DE", help="ZF catalogue market code (default: DE)")
    args = parser.parse_args()
    country = args.country.upper()
    if not re.fullmatch(r"[A-Z]{2}", country):
        parser.error("--country must be a two-letter market code")
    if args.oem is not None and not compact(args.oem):
        parser.error("--oem requires an OE number")
    if args.oem:
        oems, duplicates = {compact(args.oem): args.oem}, 0
    else:
        oems, duplicates = read_oems(args.oems)
    if not oems:
        parser.error(f"{args.oems} does not contain any OEM numbers")

    store = ArticleStore(args.output, market=country, distinguish_urls=True)
    pending = []
    for key, oem in oems.items():
        path = result_path(args.output, key)
        if not completed(path, key, country, store):
            pending.append((key, oem, path))
    with CollectionRun(args.output, "SACHS", [oem for _, oem, _ in pending],
                       skipped=len(oems) - len(pending), duplicates=duplicates) as run:
        if not pending:
            return 0
        options = Options()
        if not args.visible:
            options.add_argument("--headless=new")
        options.add_argument("--window-size=1440,1000")
        other_brands = set()
        with webdriver.Chrome(options=options) as browser:
            browser.set_page_load_timeout(30)
            catalogue = Catalogue(browser, country)
            catalogue.use_form = args.visible
            consecutive = 0
            for key, oem, path in pending:
                run.begin(oem)
                articles = []
                errors = []
                stop_reason = None
                try:
                    search_url, links = catalogue.find_articles(key)
                except (CatalogueError, WebDriverException) as error:
                    errors.append(run.failure(error, browser=browser, context="searching catalogue"))
                    stop_reason = handle_failure(error, browser, args.output)
                    links = {}

                saved = reused = 0
                for url, number in links.items():
                    if url in other_brands:
                        continue
                    try:
                        article = store.read(number, url)
                        if article is None:
                            article = catalogue.collect_article(url, number)
                            if article is None:
                                other_brands.add(url)
                                continue
                            store.save(article, browser.page_source)
                            saved += 1
                        else:
                            reused += 1
                        store.save_photos(article)
                        exact_oe = any(compact(value) == key for values in article["oe_numbers"].values()
                                       for value in values)
                        articles.append(article | {"exact_oe_reference": exact_oe})
                    except (CatalogueError, WebDriverException, OSError, ValueError) as error:
                        errors.append(run.failure(error, browser=browser, context=f"capturing article {number} at {url}"))
                        stop_reason = handle_failure(error, browser, args.output)
                        if stop_reason:
                            break
                if errors:
                    run.record("failed", articles=saved, articles_skipped=reused, detail=errors[0])
                    consecutive += 1
                    if stop_reason:
                        run.note(stop_reason)
                        break
                    if consecutive >= FAILURE_LIMIT:
                        run.note(f"Stopped after {consecutive} consecutive failed lookups. "
                                 "Unfinished lookups remain pending.")
                        break
                    continue
                consecutive = 0
                status = "no_match"
                if articles:
                    status = "matched" if any(article["exact_oe_reference"] for article in articles) else "review"
                write_json(path, {"oem": oem, "oem_key": key, "country": country,
                                  "search_url": search_url, "status": status, "articles": articles})
                detail = ""
                if status == "review":
                    detail = "SACHS articles found without an exact OE reference"
                elif links and status == "no_match":
                    detail = "Catalogue returned other brands only"
                run.record(status, articles=saved, articles_skipped=reused, detail=detail)
    return int(bool(run.counts["failed"]))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
    except (OSError, UnicodeError, CatalogueError, WebDriverException) as error:
        raise SystemExit(f"SACHS parser stopped. {error}") from error
