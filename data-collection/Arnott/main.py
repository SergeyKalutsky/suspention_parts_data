import argparse
import json
import logging
import re
import sys
from collections import Counter
from pathlib import Path
from time import monotonic, sleep

from selenium import webdriver
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    StaleElementReferenceException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collection_run import CollectionRun, download_photo, has_content, write_atomic, write_json


HOME_URL = "https://web.tecalliance.net/arnott/en/home"
ROOT = Path(__file__).resolve().parent
MAX_RETRIES = 3
APPLICATION_TIMEOUT = 45
LOGGER = logging.getLogger("arnott")
VEHICLE_BRAND = '[ta-name="linkage-brand"]'
VEHICLE_ROW = '[ta-name="vehicle-linkage__item"]'
VEHICLE_DIALOG = (By.CSS_SELECTOR, ".vehicle-linkages-table-wrapper")
NO_RESULTS_TEXT = re.compile(
    r"\b(?:no (?:search )?(?:results|articles|products|parts) (?:were )?found"
    r"|(?:did not|didn't) (?:return|find) any (?:results|articles|products|parts))\b"
    r"|^[ \t]*no (?:search )?(?:results|matches)\.?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)


def get_image(driver, number):
    url = driver.execute_script("""
        return document.querySelector(
            'img[src*="/images/3200/"]'
        )?.src || null;
    """)

    if not url:
        return None

    return {"url": url, "path": f"images/{number}.webp"}


def save_image(image):
    if image is not None:
        download_photo(ROOT, image["url"], relative=Path(image["path"]))


def valid_capture(path, data):
    if not isinstance(data, dict) or data.get("article") != path.stem or not has_content(path.with_suffix(".html")):
        return False
    if not isinstance(data.get("criteria"), dict) or not isinstance(data.get("oe_numbers"), dict):
        return False
    if not isinstance(data.get("vehicles"), list) or "images" not in data:
        return False
    image = data["images"]
    return image is None or (
        isinstance(image, dict) and image.get("url")
        and image.get("path") in {f"images/{path.stem}.jpg", f"images/{path.stem}.webp"}
    )


def get_criteria(driver):
    return driver.execute_script("""
        return Object.fromEntries(
            [...document.querySelectorAll('tr[ta-name]')]
                .filter(row => row.querySelector('th') &&
                               row.querySelector('td'))
                .map(row => [
                    row.querySelector('th').textContent.trim(),
                    row.querySelector('td').textContent.trim()
                ])
        );
    """)


def get_oe_numbers(driver, wait):
    tables = driver.find_elements(
        By.CSS_SELECTOR, "part-detail-v2-oe-table"
    )

    table = next((t for t in tables if t.is_displayed()), None)

    if table is None:
        return {}

    dropdown = table.find_element(
        By.CSS_SELECTOR, ".p-autocomplete-dropdown"
    )

    brand_input = table.find_element(
        By.CSS_SELECTOR, 'input[role="combobox"]'
    )

    def collect_numbers():
        for btn in table.find_elements(
            By.CSS_SELECTOR, '[ta-name="show-more-button"]'
        ):
            if btn.is_displayed():
                btn.click()

        return driver.execute_script("""
            return [...new Set(
                [...arguments[0].querySelectorAll('[ta-name="oe-number"]')]
                    .map(el => el.getAttribute('ta-value'))
            )];
        """, table)

    # Single manufacturer
    if not dropdown.is_enabled():
        return {
            brand_input.get_attribute("value"): collect_numbers()
        }

    # Multiple manufacturers
    dropdown.click()

    options = wait.until(
        EC.visibility_of_all_elements_located(
            (By.CSS_SELECTOR, '[role="option"]')
        )
    )

    brands = [option.text.strip() for option in options]

    result = {}

    for i, brand in enumerate(brands):
        if i > 0:
            dropdown.click()

        options = wait.until(
            EC.visibility_of_all_elements_located(
                (By.CSS_SELECTOR, '[role="option"]')
            )
        )

        next(opt for opt in options if opt.text.strip() == brand).click()

        wait.until(
            lambda d: brand_input.get_attribute("value") == brand
        )

        sleep(0.5)

        result[brand] = collect_numbers()

    return result

def application_click(locator):
    def click(container):
        element = EC.element_to_be_clickable(locator)(container)
        if not element:
            return False
        try:
            element.click()
        except ElementClickInterceptedException:
            return False
        return True

    return click


def click_article_control(wait, locator, message):
    def click(browser):
        element = EC.element_to_be_clickable(locator)(browser)
        if not element:
            return False
        browser.execute_script("arguments[0].click();", element)
        return element

    return wait.until(click, message)


def get_vehicles(driver):
    wait = WebDriverWait(driver, APPLICATION_TIMEOUT, ignored_exceptions=(StaleElementReferenceException,))
    car_tab_locator = (By.CSS_SELECTOR, 'part-detail-v2-tab-view [role="tab"]:has(.ta-icon-car)')
    if not driver.find_elements(*car_tab_locator):
        LOGGER.debug("Article has no Vehicle linkage tab")
        return []

    click_tab = application_click(car_tab_locator)

    def open_vehicle_tab(browser):
        tab = browser.find_element(*car_tab_locator)
        return tab.get_attribute("aria-selected") == "true" or click_tab(browser)

    def selected_panel(browser):
        tab = browser.find_element(*car_tab_locator)
        return tab.get_attribute("aria-selected") == "true" and tab.get_attribute("aria-controls")

    wait.until(open_vehicle_tab, "Vehicle linkage tab did not become clickable")
    panel_id = wait.until(selected_panel, "Vehicle linkage tab did not become selected")
    panel_locator = (By.ID, panel_id)
    brand_buttons = wait.until(
        EC.visibility_of_any_elements_located((By.CSS_SELECTOR, f'#{panel_id} {VEHICLE_BRAND}')),
        "Vehicle linkage panel did not show any application brands",
    )
    brands = [(button.get_attribute("ta-value"), button.text.strip()) for button in brand_buttons]

    vehicles = []
    visible_dialogs = EC.visibility_of_any_elements_located(VEHICLE_DIALOG)

    def read_visible_dialog(browser):
        wrappers = visible_dialogs(browser)
        if not wrappers:
            return False
        return browser.execute_script("""
            const rows = [...arguments[0].querySelectorAll(arguments[1])]
                .filter(row => row.getClientRects().length);
            const vehicles = rows.map(row => {
                const cells = row.querySelectorAll('th');
                const vehicle = cells[0]?.querySelector('a');
                if (cells.length < 8 || !vehicle) return null;
                return {
                    ktype: row.getAttribute('ta-value'),
                    vehicle: vehicle.textContent.trim(),
                    years: cells[2].textContent.trim(),
                    kw: cells[4].textContent.trim(),
                    hp: cells[5].textContent.trim(),
                    cc: cells[6].textContent.trim(),
                    body: cells[7].textContent.trim()
                };
            });
            return vehicles.length > 0 && vehicles.every(Boolean) ? vehicles : false;
        """, wrappers[0], VEHICLE_ROW)

    close_button = (
        By.XPATH,
        './ancestor::*[@role="dialog"][1]'
        '//*[contains(concat(" ", normalize-space(@class), " "), " p-dialog-header-close ")]',
    )
    for brand_id, brand_name in brands:
        brand = f"{brand_name} ({brand_id})"
        started = monotonic()
        LOGGER.debug("Opening Application dialog for %s", brand)
        selector = f'{VEHICLE_BRAND}[ta-value="{brand_id}"]'
        click_brand = application_click((By.CSS_SELECTOR, selector))
        wait.until(
            lambda browser: click_brand(browser.find_element(*panel_locator)),
            f"Application link for {brand} did not become clickable",
        )
        rows = wait.until(read_visible_dialog, f"Application dialog for {brand} did not show readable vehicle rows")

        for row in rows:
            row["brand"] = brand_name
            row["brand_id"] = brand_id
            vehicles.append(row)

        LOGGER.debug("Read %d Application rows for %s after %.1fs", len(rows), brand, monotonic() - started)
        close_dialog = application_click(close_button)

        def close_visible_dialog(browser):
            wrappers = visible_dialogs(browser)
            return wrappers and close_dialog(wrappers[0])

        wait.until(
            close_visible_dialog,
            f"Application dialog close button for {brand} did not become clickable",
        )
        wait.until(
            lambda browser: not visible_dialogs(browser),
            f"Application dialog for {brand} did not close",
        )

    return vehicles


def search_result(driver, rows_locator):
    rows = driver.find_elements(*rows_locator)
    if rows:
        articles = []
        for row in rows:
            def cell(column):
                cells = row.find_elements(By.CSS_SELECTOR, f'[col-id="{column}"]')
                return cells[0].text.strip() if cells else ""

            number = cell("articleNo")
            description = cell("description")
            if not number or not description:
                return False
            articles.append({"row_id": row.get_attribute("row-id"), "article": number,
                             "description": description, "status": cell("stateText")})
        return articles

    overlays = driver.find_elements(
        By.CSS_SELECTOR, ".ag-overlay-no-rows-center, .ag-overlay-no-rows-wrapper"
    )
    if any(overlay.is_displayed() for overlay in overlays):
        return "empty"

    page_text = driver.execute_script("return document.body?.innerText || '';")
    if NO_RESULTS_TEXT.search(page_text):
        return "empty"

    return False


class SearchResultsTimeout(TimeoutException):
    pass


def collect_oem(driver, wait, oem, pages, saved_articles, seen_articles, stats, context, run):
    context["stage"] = "submitting OEM search"
    search_input = wait.until(EC.element_to_be_clickable((By.ID, "part-search-input")))
    search_input.clear()
    search_input.send_keys(oem)
    search_btn = driver.find_element(By.CSS_SELECTOR, 'button[ta-name="search-button"]')
    search_btn.click()
    sleep(3)

    rows_selector = ".ag-center-cols-container .ag-row"
    rows_locator = (By.CSS_SELECTOR, rows_selector)
    context["stage"] = "waiting for search results"
    try:
        result = wait.until(lambda d: search_result(d, rows_locator))
    except TimeoutException:
        result = search_result(driver, rows_locator)

    if result == "empty":
        return "no_match"
    if not result:
        raise SearchResultsTimeout("Neither result rows nor a no-results message appeared")

    LOGGER.debug("OEM %s returned %d search rows", oem, len(result))
    context["stage"] = "reading search results"
    for article in result:
        row_id = article["row_id"]
        number = article["article"]
        json_path = pages / f"{number}.json"

        first_encounter = json_path not in seen_articles
        seen_articles.add(json_path)
        if json_path not in saved_articles and json_path.exists():
            try:
                cached = json.loads(json_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cached = None
            if valid_capture(json_path, cached):
                context.update(article=number, stage="restoring article photo")
                save_image(cached["images"])
                saved_articles.add(json_path)
        if json_path in saved_articles:
            if first_encounter:
                stats["articles_skipped"] += 1
                LOGGER.debug("OEM %s already has a saved article %s", oem, number)
            continue

        context.update(article=number, stage="opening article details")
        LOGGER.debug("OEM %s opening article %s", oem, number)
        selector = f'[row-id="{row_id}"] [col-id="articleNo"] a'

        link = click_article_control(
            wait, (By.CSS_SELECTOR, selector), "Article result link did not become clickable",
        )

        context["stage"] = "opening article information"
        click_article_control(
            wait, (By.XPATH, "//*[normalize-space(text())='Article information...']"),
            "Article information control did not become clickable",
        )
        sleep(5)
        wait.until(EC.staleness_of(link))
        wait.until(
            EC.visibility_of_any_elements_located((By.CSS_SELECTOR, 'part-detail-v2-tab-view [role="tab"]')),
            "Article detail tabs did not become visible",
        )

        data = {
            "article": number,
            "description": article["description"],
            "status": article["status"],
        }
        context["stage"] = "reading article criteria"
        data["criteria"] = get_criteria(driver)
        context["stage"] = "finding article image"
        data["images"] = get_image(driver, number)
        context["stage"] = "reading OE numbers"
        data["oe_numbers"] = get_oe_numbers(driver, wait)
        context["stage"] = "reading Application dialogs"
        run.note(f"  {number} reading Application")
        data["vehicles"] = get_vehicles(driver)

        context["stage"] = "saving article"
        write_atomic(pages / f"{number}.html", driver.page_source.encode("utf-8"))
        write_json(json_path, data)
        stats["articles_saved"] += 1
        context["stage"] = "downloading article image"
        save_image(data["images"])
        saved_articles.add(json_path)
        run.note(f"  {number} saved with {len(data['vehicles'])} vehicle rows")

        context["stage"] = "returning to search results"
        driver.back()

        wait.until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, rows_selector)
            )
        )

    return "matched"


def close_browser(driver):
    if driver is not None:
        try:
            driver.quit()
        except (WebDriverException, OSError):
            LOGGER.warning("Could not close Chrome", exc_info=True)


def merge_progress(current, archived):
    """Reuse completed searches while retaining any interrupted work for retry."""
    completed = set(current.get("completed", []))
    unfinished = set(current.get("unfinished", []))
    articles = dict(current.get("articles_by_oem", {}))
    blocked = set(archived.get("unfinished", [])) | {archived.get("pending")}
    blocked.update(unfinished)
    blocked.add(current.get("pending"))
    for key in set(archived["completed"]) - blocked - completed:
        completed.add(key)
        if key in archived.get("articles_by_oem", {}):
            articles[key] = archived["articles_by_oem"][key]
    return {**current, "completed": sorted(completed), "articles_by_oem": articles}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--merge-progress", type=Path, help="Reuse a checkpoint after copying its captures")
    parser.add_argument("--first", help="Prioritize one unchecked OE in the queue")
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    stats = Counter()
    pages = ROOT / "pages"
    pages.mkdir(exist_ok=True)
    saved_articles = set()
    unreadable = []
    for path in pages.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as error:
            unreadable.append((path, str(error)))
            continue
        if valid_capture(path, data) and (data["images"] is None or has_content(ROOT / data["images"]["path"])):
            saved_articles.add(path)
    saved_numbers = {path.stem for path in saved_articles}

    checkpoint_path = ROOT / ".arnott-progress.json"
    progress = {}
    if checkpoint_path.exists():
        progress = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    if args.merge_progress:
        archived = json.loads(args.merge_progress.read_text(encoding="utf-8"))
        progress = merge_progress(progress, archived)
        write_json(checkpoint_path, progress)
    completed = set(progress.get("completed", []))
    unfinished = set(progress.get("unfinished", []))
    articles_by_oem = progress.get("articles_by_oem", {})
    pending = progress.get("pending")
    queue = []
    seen = set()
    for line in (ROOT / "oems.txt").read_text(encoding="utf-8-sig").splitlines():
        oem = line.strip()
        if not oem:
            continue
        key = oem.upper()
        if key in seen:
            stats["duplicates"] += 1
            continue
        seen.add(key)
        if (key in completed and key not in unfinished and key != pending
                and saved_numbers.issuperset(articles_by_oem.get(key, []))):
            stats["completed_skipped"] += 1
        else:
            queue.append((key, oem))
    if pending or args.first:
        first = (args.first or "").strip().upper()
        queue.sort(key=lambda item: (item[0] != pending, item[0] != first))

    driver = None
    with CollectionRun(ROOT / "results", "Arnott", [oem for _, oem in queue],
                       skipped=stats["completed_skipped"], duplicates=stats["duplicates"]) as run:
        run.note(f"{len(saved_articles)} saved articles on disk")
        if unreadable:
            run.note(f"Could not read {len(unreadable)} saved JSON files")
            for path, error in unreadable:
                LOGGER.warning("Could not read saved article %s | %s", path, error)
        try:
            for key, oem in queue:
                run.begin(oem)
                completed.discard(key)
                write_json(checkpoint_path, {
                    "completed": sorted(completed), "unfinished": sorted(unfinished), "pending": key,
                    "articles_by_oem": articles_by_oem,
                })
                seen_articles = set()
                article_stats = Counter()
                detail = ""
                for attempt in range(MAX_RETRIES + 1):
                    context = {"stage": "starting Chrome", "article": None}
                    try:
                        if driver is None:
                            options = Options()
                            if args.headless:
                                options.add_argument("--headless=new")
                            options.add_argument("--window-size=1440,1000")
                            driver = webdriver.Chrome(options=options)
                            driver.set_page_load_timeout(30)
                            context["stage"] = "loading catalogue home"
                            driver.get(HOME_URL)
                            wait = WebDriverWait(driver, 15, ignored_exceptions=(StaleElementReferenceException,))
                            context["stage"] = "accepting catalogue cookies"
                            wait.until(EC.element_to_be_clickable((
                                By.ID, "ppms_cm_agree-to-all"
                            )), "Cookie consent button did not become clickable").click()
                        else:
                            context["stage"] = "loading catalogue home"
                            driver.get(HOME_URL)

                        outcome = collect_oem(
                            driver, wait, oem, pages, saved_articles, seen_articles, article_stats, context, run,
                        )
                    except Exception as error:
                        subject = f"attempt {attempt + 1}/{MAX_RETRIES + 1} while {context['stage']}"
                        if context["article"]:
                            subject += f" for article {context['article']}"
                        retry = attempt < MAX_RETRIES
                        detail = run.failure(error, browser=driver, context=subject, retry=retry)
                        close_browser(driver)
                        driver = None
                        if not retry:
                            outcome = "unconfirmed" if isinstance(error, SearchResultsTimeout) else "failed"
                            break
                        sleep(2 ** attempt)
                    else:
                        detail = ""
                        break

                if outcome in {"matched", "no_match"}:
                    completed.add(key)
                    unfinished.discard(key)
                    articles_by_oem[key] = sorted(path.stem for path in seen_articles) if outcome == "matched" else []
                else:
                    unfinished.add(key)
                write_json(checkpoint_path, {
                    "completed": sorted(completed), "unfinished": sorted(unfinished), "pending": None,
                    "articles_by_oem": articles_by_oem,
                })
                run.record(outcome, articles=article_stats["articles_saved"],
                           articles_skipped=article_stats["articles_skipped"], detail=detail)
        finally:
            close_browser(driver)


if __name__ == "__main__":
    main()
