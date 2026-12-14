import argparse
import base64
import binascii
import json
import os
import re
from hashlib import sha256
from pathlib import Path
from stat import S_ISREG
from tempfile import NamedTemporaryFile
from time import sleep
from urllib.parse import urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC


ROOT = Path(__file__).resolve().parent
CATALOG_URL = "https://web1.carparts-cat.com/default.aspx"
SEARCH_QUERY = (
    "14=4&230=28&1271=71&1272=45c4d36b-1aec-4eeb-b7bc-4c586e63b92b"
    "&10=A87C4ABC51A944D6A768884E9CCD1D77370001&12=2192"
)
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


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    file = NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False)
    temporary = Path(file.name)
    try:
        with file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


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
            path = Path("images") / f"article-{filename_key(number.upper())}.{ext}"
            write_atomic(root / path, content)
            image = {"path": path.as_posix()}
        else:
            image = {"url": urljoin(base_url, src)}

    linked = soup.find(string=re.compile(r"Show linked vehicles\s*\(\d+\)"))
    return {
        "linked_vehicle_count": int(re.search(r"\((\d+)\)", linked)[1]) if linked else None,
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


def collect_oem(driver, oem, root):
    query = urlencode({"1116": oem, "txt_articleSearch": oem})
    search_url = f"{CATALOG_URL}?{SEARCH_QUERY}&{query}"
    driver.get(search_url)
    wait = WebDriverWait(driver, 15, ignored_exceptions=(StaleElementReferenceException,))
    # Expired catalogue links can land on Home without running the requested search.
    if driver.title.strip() == "Home":
        field = wait.until(EC.element_to_be_clickable((By.ID, "tp_articlesearch_txt_articleSearch")))
        field.clear()
        field.send_keys(oem)
        driver.find_element(By.ID, "tp_articlesearch_articleSearch_imgBtn").click()
        search_url = driver.current_url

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
        sleep(2)
        driver.get(href)
        wait.until(EC.presence_of_element_located(DETAIL_ROWS), f"Missing article table for {number}")
        articles.append(parse_article(driver.page_source, driver.current_url, number, root))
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
    if not articles:
        return False
    for article in articles:
        if not isinstance(article, dict) or not article.get("article") or "image" not in article:
            return False
        if not isinstance(article.get("utility_numbers"), list):
            return False
        image = article["image"]
        if image is None:
            continue
        if not isinstance(image, dict):
            return False
        if "path" in image:
            relative = image["path"]
            if not isinstance(relative, str) or not re.fullmatch(
                r"images/article-[A-Z0-9a-f._~\-]+\.[a-z0-9.+-]+", relative
            ):
                return False
            try:
                status = (root / relative).stat()
                if not S_ISREG(status.st_mode) or status.st_size == 0:
                    return False
            except FileNotFoundError:
                return False
        elif not image.get("url"):
            return False
    return True


def close_browser(driver):
    if driver is not None:
        try:
            driver.quit()
        except (WebDriverException, OSError):
            pass


def main(root=ROOT, *, only_oems=None, headless=False):
    numbers = only_oems
    if numbers is None:
        numbers = (root / "oems.txt").read_text(encoding="utf-8-sig").splitlines()
    oems = {}
    for line in numbers:
        oem = line.strip()
        if oem:
            oems.setdefault(oem.upper(), oem)

    pending = []
    for key, oem in oems.items():
        path = root / "results" / f"oem-{filename_key(key)}.json"
        if not is_complete(path, key, root):
            if path.exists():
                print(f"{oem} has an incomplete or unreadable result. Recollecting it.", flush=True)
            pending.append((oem, path))

    total = len(oems)
    done = total - len(pending)
    failed = retries = 0
    driver = None
    print(f"OEMs {done}/{total} done, {total - done} remaining.", flush=True)
    try:
        for oem, path in pending:
            for attempt in range(1, MAX_ATTEMPTS + 1):
                try:
                    if driver is None:
                        options = Options()
                        options.add_argument("--start-maximized")
                        if headless:
                            options.add_argument("--headless")
                        driver = webdriver.Chrome(options=options)
                        driver.set_page_load_timeout(30)
                    result = collect_oem(driver, oem, root)
                except (WebDriverException, CatalogError) as error:
                    close_browser(driver)
                    driver = None
                    reason = (error.msg if isinstance(error, WebDriverException) else str(error)) or ""
                    reason = reason.strip().split("\n", 1)[0] or type(error).__name__
                    if attempt == MAX_ATTEMPTS:
                        failed += 1
                        print(f"{oem} still pending after {attempt} attempts. {reason}", flush=True)
                        break
                    retries += 1
                    delay = 3 ** attempt
                    print(f"{oem} attempt {attempt} failed. {reason} Retrying in {delay}s.", flush=True)
                    sleep(delay)
                else:
                    data = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
                    write_atomic(path, data.encode("utf-8"))
                    done += 1
                    if result.get("status") == "no_match":
                        outcome = "no matching products"
                    else:
                        outcome = f"saved {len(result['articles'])} article(s)"
                    print(
                        f"{oem} {outcome}. "
                        f"OEMs {done}/{total} done, {total - done} remaining.",
                        flush=True,
                    )
                    break
    finally:
        close_browser(driver)
        print(
            f"OEMs {done}/{total} done, {total - done} remaining "
            f"({failed} failed this run, {retries} retries).",
            flush=True,
        )
    return int(bool(failed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Collect Miessler Automotive catalog results by OE number.")
    parser.add_argument("--oem", action="append", metavar="NUMBER",
                        help="Search this OE number instead of the queue. Repeat for multiple numbers.")
    parser.add_argument("--headless", action="store_true", help="Run Chrome without a visible window.")
    args = parser.parse_args()
    if args.oem and any(not oem.strip() for oem in args.oem):
        parser.error("--oem requires a non-blank number")
    try:
        raise SystemExit(main(only_oems=args.oem, headless=args.headless))
    except KeyboardInterrupt:
        raise SystemExit(130)
    except OSError as error:
        raise SystemExit(f"Miessler Automotive parser stopped. {error}") from error
