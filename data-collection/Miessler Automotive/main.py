import sys
import argparse
import base64
import binascii
import json
import re
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from time import sleep
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collection_run import ArticleStore, CollectionRun, PHOTO_EXTENSIONS, webp_bytes, write_atomic


ROOT = Path(__file__).resolve().parent
CATALOG_URL = "https://web1.carparts-cat.com/default.aspx"
CATALOG_HOME = f"{CATALOG_URL}?11=370&14=4"
PARTS_INPUT = (By.ID, "tp_articlesearch_txt_articleSearch")
PARTS_BUTTON = (By.ID, "tp_articlesearch_articleSearch_imgBtn")
RESULT_LINKS = (By.CSS_SELECTOR, 'a[title="Part Number"]')
DETAIL_ROWS = (By.CSS_SELECTOR, "#ad_tbl_main_allg_info tr.ad_artlist_row")
NO_PRODUCTS = "No products were found which correspond to the search word"
MAX_ATTEMPTS = 3


class CatalogError(Exception):
    pass


def filename_key(value):
    if re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{0,79}", value):
        return value
    return "~" + sha256(value.encode("utf-8")).hexdigest()


def parse_article(html, base_url, expected_number, root):
    soup = BeautifulSoup(html, "html.parser")

    def clean(text):
        return " ".join(text.split())

    def parse_table(selector):
        result = {}

        for row in soup.select(f"{selector} tr.ad_artlist_row"):
            cells = row.find_all("td", recursive=False)

            if len(cells) == 2:
                key = clean(cells[0].get_text())
                value = clean(cells[1].get_text())
                result[key] = value

        return result

    # General and technical information
    info = parse_table("#ad_tbl_main_allg_info")
    criteria = parse_table("#ad_pnl_artikel_kriterien")
    # Keep product descriptions separate from the accessory and OE lists.
    for section in ("Brief", "General"):
        panel = soup.find(id=f"panelToExtend_{section}_Informationart")
        if panel:
            description = clean(panel.get_text(" ", strip=True))
            if description:
                info[f"{section} Information"] = description

    number = info.get("Part Number")
    if not number or "".join(number.split()).upper() != "".join(expected_number.split()).upper():
        raise CatalogError(f"Expected article {expected_number}, got {number!r}")

    # Brand and product type
    title = soup.select_one("#ad_pkw_2")
    title = clean(title.get_text()) if title else ""

    brand, _, product_type = title.partition(" - ")

    # OE cross-references grouped by manufacturer
    oe_numbers = {}
    current_brand = None

    for row in soup.select("#ad_tbl_oenr tr"):
        if "ad_tbl_oenr_keyBez" in row.get("class", []):
            current_brand = clean(row.get_text())
            oe_numbers.setdefault(current_brand, [])

        elif current_brand:
            for link in row.select("a.ad_reference_nr"):
                oe = "".join(link.get_text().split())

                if oe not in oe_numbers[current_brand]:
                    oe_numbers[current_brand].append(oe)

    # Replacement numbers
    replacements = [
        clean(link.get_text())
        for link in soup.select("#pnl_ersatznummern a.ad_reference_nr")
    ]

    utility_numbers = list(dict.fromkeys(
        clean(link.get_text())
        for link in soup.select("#pnl_gebrauchsnummern a.ad_reference_nr")
        if clean(link.get_text())
    ))

    # First product image only
    image = None
    img = soup.select_one("#ad_img_main_picture[src]") or soup.select_one(".ad_tbl_bilder_pnl img[src]")

    if img and img.get("src"):
        src = img["src"]

        if src.startswith("data:image/"):
            header, separator, encoded = src.partition(",")
            match = re.fullmatch(r"data:image/([a-z0-9.+-]+);base64", header, re.IGNORECASE)
            if not (separator and match and encoded):
                raise CatalogError(f"Invalid embedded image for article {number}")
            ext = match[1].lower()
            ext = {"jpeg": "jpg", "svg+xml": "svg"}.get(ext, ext)
            try:
                content = base64.b64decode("".join(encoded.split()), validate=True)
            except binascii.Error as error:
                raise CatalogError(f"Invalid embedded image for article {number}") from error
            if not content:
                raise CatalogError(f"Empty embedded image for article {number}")
            if f".{ext}" in PHOTO_EXTENSIONS:
                content = webp_bytes(BytesIO(content))
                ext = "webp"
            path = Path("images") / f"article-{filename_key(number.upper())}.{ext}"
            write_atomic(root / path, content)
            image = {"path": path.as_posix()}
        else:
            image = {"url": urljoin(base_url, src)}

    linked = soup.find(string=re.compile(r"Show linked vehicles\s*\(\d+\)"))
    count = int(re.search(r"\((\d+)\)", linked)[1]) if linked else None
    if count is not None:
        info["Linked vehicles (count)"] = str(count)
    return {
        "linked_vehicle_count": count,
        "article": number,
        "brand": brand,
        "product_type": product_type,
        "info": info,
        "criteria": criteria,
        "oe_numbers": oe_numbers,
        "utility_numbers": utility_numbers,
        "replacements": replacements,
        "image": image,
    }


def parse_vehicle_rows(html, expected_number, make, series):
    """Parse the vehicle-type tab for one selected model series."""
    soup = BeautifulSoup(html, "html.parser")
    if expected_number not in set(soup.stripped_strings):
        raise CatalogError(f"Vehicle list does not identify {expected_number}")
    vehicles = []
    for row in soup.select("tr.row.hover_light"):
        cells = [" ".join(td.stripped_strings) for td in row.find_all("td", recursive=False)]
        if len(cells) != 9:
            raise CatalogError(f"Unexpected vehicle columns for {expected_number}")
        model, _, dates, kw, hp, cc, cylinders, engine, fuel = cells
        if not model or not dates or not kw:
            raise CatalogError(f"Incomplete vehicle row for {expected_number}")
        vehicle = f"{series} {model} {kw} kW"
        if engine:
            vehicle += f" ({engine})"
        vehicles.append(dict(brand=make, vehicle=vehicle, years=dates,
                             kw=kw, hp=hp, cc=cc, cylinders=cylinders, engine=engine, fuel=fuel))
    return vehicles


def collect_oem(driver, oem, root):
    wait = WebDriverWait(driver, 15, ignored_exceptions=(StaleElementReferenceException,))
    if not driver.find_elements(*PARTS_INPUT):
        driver.get(CATALOG_HOME)
    search_input = wait.until(
        EC.element_to_be_clickable(PARTS_INPUT), "Miessler Parts lookup field did not become available",
    )
    search_input.clear()
    search_input.send_keys(oem)
    wait.until(
        EC.element_to_be_clickable(PARTS_BUTTON), "Miessler Parts lookup button did not become available",
    ).click()
    wait.until(EC.staleness_of(search_input), f"Miessler did not open a new search page for OEM {oem}")

    def submitted_search(browser):
        url = browser.current_url
        terms = parse_qs(urlsplit(url).query).get("1116", [])
        return url if [term.casefold() for term in terms] == [oem.casefold()] else False

    search_url = wait.until(submitted_search, f"Miessler did not confirm the submitted OEM {oem} in the results URL")

    def search_result(browser):
        links = [
            (element.get_attribute("href"), element.text.strip())
            for element in browser.find_elements(*RESULT_LINKS)
            if element.is_displayed()
        ]
        if links:
            return links, False
        page_text = " ".join(browser.find_element(By.TAG_NAME, "body").text.split())
        if NO_PRODUCTS in page_text:
            return [], True
        return False

    links, no_match = wait.until(search_result, f"No recognizable search results for OEM {oem}")
    if no_match:
        return {"oem": oem, "search_url": search_url, "status": "no_match", "articles": []}

    store = ArticleStore(root, distinguish_urls=True)
    articles = []
    seen = set()
    for href, number in links:
        key = "".join(number.upper().split())
        if key in seen:
            continue
        try:
            url = urlsplit(href or "")
        except ValueError as error:
            raise CatalogError(f"Malformed article URL for OEM {oem}") from error
        if (url.scheme, url.netloc) != ("https", urlsplit(CATALOG_URL).netloc) or not number:
            raise CatalogError(f"Unexpected article link for OEM {oem}")
        article = store.read(number, href)
        image = article.get("image") if article is not None else None
        missing_embedded_photo = image and not image.get("url") and not store.has_photo(image)
        if article is None or not isinstance(article.get("utility_numbers"), list) or missing_embedded_photo:
            sleep(2)
            driver.get(href)
            wait.until(EC.presence_of_element_located(DETAIL_ROWS), f"Missing article table for {number}")
            html = driver.page_source
            article = parse_article(html, driver.current_url, number, root)
            article["source_url"] = href
            store.save(article, html)
        try:
            store.save_photos(article)
        except (OSError, ValueError) as error:
            raise CatalogError(f"Could not save photo for {number}: {error}") from error
        articles.append(article)
        seen.add(key)

    return {"oem": oem, "search_url": search_url, "articles": articles}


def is_complete(path, key, root):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (UnicodeError, json.JSONDecodeError):
        return False

    if not isinstance(data, dict) or not isinstance(data.get("oem"), str) or data["oem"].upper() != key:
        return False
    articles = data.get("articles")
    if not isinstance(articles, list):
        return False
    if data.get("status") == "no_match":
        return not articles
    store = ArticleStore(root, distinguish_urls=True)
    return bool(articles) and all(
        isinstance(article, dict) and "image" in article and store.complete(article)
        and isinstance(article.get("utility_numbers"), list)
        for article in articles
    )


def close_browser(driver):
    if driver is not None:
        try:
            driver.quit()
        except (WebDriverException, OSError):
            pass


def main(root=ROOT, *, only_oems=None, oems_path=None, headless=False):
    numbers = only_oems
    if numbers is None:
        queue = oems_path if oems_path is not None else root / "oems.txt"
        numbers = queue.read_text(encoding="utf-8-sig").splitlines()
    oems = {}
    duplicates = 0
    for line in numbers:
        oem = line.strip()
        if oem:
            key = oem.upper()
            duplicates += key in oems
            oems.setdefault(key, oem)

    pending = []
    for key, oem in oems.items():
        path = root / "results" / f"oem-{filename_key(key)}.json"
        if not is_complete(path, key, root):
            pending.append((oem, path))

    driver = None
    with CollectionRun(root / "results", "Miessler Automotive", [oem for oem, _ in pending],
                       skipped=len(oems) - len(pending), duplicates=duplicates) as run:
        try:
            for oem, path in pending:
                run.begin(oem)
                if path.exists():
                    run.note(f"  {oem} has an incomplete saved result. Recollecting it.")
                for attempt in range(1, MAX_ATTEMPTS + 1):
                    try:
                        if driver is None:
                            options = Options()
                            options.add_argument("--start-maximized")
                            if headless:
                                options.add_argument("--headless=new")
                                options.add_argument("--window-size=1440,1000")
                            driver = webdriver.Chrome(options=options)
                            driver.set_page_load_timeout(30)
                        result = collect_oem(driver, oem, root)
                    except (WebDriverException, CatalogError, OSError) as error:
                        retry = attempt < MAX_ATTEMPTS
                        detail = run.failure(error, browser=driver, context=f"attempt {attempt}/{MAX_ATTEMPTS}", retry=retry)
                        close_browser(driver)
                        driver = None
                        if retry:
                            sleep(3 ** attempt)
                            continue
                        run.record("failed", detail=detail)
                    else:
                        data = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
                        write_atomic(path, data.encode("utf-8"))
                        run.record(result.get("status", "matched"), articles=len(result["articles"]))
                    break
        finally:
            close_browser(driver)
    return int(bool(run.counts["failed"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Collect Miessler Automotive catalog results by OE number.")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--oem", action="append", metavar="NUMBER",
                        help="Search this OE number instead of the queue. Repeat for multiple numbers.")
    inputs.add_argument("--oems", type=Path, metavar="FILE",
                        help="Read one OE number per line from a UTF-8 file (default: oems.txt beside this script).")
    parser.add_argument("--headless", action="store_true", help="Run Chrome without a visible window.")
    args = parser.parse_args()
    if args.oem and any(not oem.strip() for oem in args.oem):
        parser.error("--oem requires a non-blank number")
    if args.oem and any(oem.strip().lower().endswith(".txt") for oem in args.oem):
        parser.error("--oem takes one OE number. Use --oems FILE for a queue file.")
    try:
        raise SystemExit(main(only_oems=args.oem, oems_path=args.oems, headless=args.headless))
    except KeyboardInterrupt:
        raise SystemExit(130)
    except OSError as error:
        raise SystemExit(f"Miessler Automotive parser stopped. {error}") from error
