import json
import re
from collections import Counter
from pathlib import Path
from time import monotonic, sleep

import requests
from selenium import webdriver
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC


HOME_URL = "https://web.tecalliance.net/arnott/en/home"
MAX_RETRIES = 3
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

    Path("images").mkdir(exist_ok=True)
    path = Path("images") / f"{number}.jpg"

    if not path.exists():
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        temporary = path.with_suffix(".jpg.tmp")
        temporary.write_bytes(response.content)
        temporary.replace(path)

    return {
        "url": url,
        "path": path.as_posix()
    }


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

def get_vehicles(driver, wait):
    car_tab_locator = (By.XPATH, '//*[@role="tab"][.//*[contains(concat(" ", normalize-space(@class), " "), " ta-icon-car ")]]')
    if not driver.find_elements(*car_tab_locator):
        return []

    car_tab = wait.until(EC.element_to_be_clickable(car_tab_locator))
    panel_id = car_tab.get_attribute("aria-controls")
    if car_tab.get_attribute("aria-selected") != "true":
        car_tab.click()

    panel = wait.until(
        EC.visibility_of_element_located((By.ID, panel_id)),
        "Arnott vehicle tab panel did not become visible",
    )
    brands = driver.execute_script("""
        return [...arguments[0].querySelectorAll('[ta-name="linkage-brand"]')]
            .map(el => ({
                id: el.getAttribute('ta-value'),
                name: el.textContent.trim()
            }));
    """, panel)

    vehicles = []

    for brand in brands:
        selector = (
            f'[ta-name="linkage-brand"][ta-value="{brand["id"]}"]'
        )

        btn = wait.until(
            EC.element_to_be_clickable((By.CSS_SELECTOR, selector))
        )
        btn.click()

        wait.until(
            EC.presence_of_element_located((
                By.CSS_SELECTOR,
                '[ta-name="vehicle-linkage__item"]'
            ))
        )

        rows = driver.execute_script("""
            return [...document.querySelectorAll(
                '[ta-name="vehicle-linkage__item"]'
            )].map(row => {
                const cells = row.querySelectorAll('th');

                return {
                    ktype: row.getAttribute('ta-value'),
                    vehicle: cells[0].querySelector('a').textContent.trim(),
                    years: cells[2].textContent.trim(),
                    kw: cells[4].textContent.trim(),
                    hp: cells[5].textContent.trim(),
                    cc: cells[6].textContent.trim(),
                    body: cells[7].textContent.trim()
                };
            });
        """)

        for row in rows:
            row["brand"] = brand["name"]
            row["brand_id"] = brand["id"]
            vehicles.append(row)

        driver.find_element(
            By.CSS_SELECTOR, ".p-dialog-header-close"
        ).click()

        wait.until(
            EC.invisibility_of_element_located((
                By.CSS_SELECTOR, ".vehicle-linkages-table-wrapper"
            ))
        )

    return vehicles


def get_saved_oems(data):
    numbers = data.get("oe_numbers", [])
    groups = numbers.values() if isinstance(numbers, dict) else [numbers]
    return {
        number.strip().upper()
        for group in groups if isinstance(group, list)
        for number in group if isinstance(number, str) and number.strip()
    }


def write_json(path, data):
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
    temporary.replace(path)


def search_result(driver, rows_locator):
    rows = driver.find_elements(*rows_locator)
    if rows:
        return rows

    overlays = driver.find_elements(
        By.CSS_SELECTOR, ".ag-overlay-no-rows-center, .ag-overlay-no-rows-wrapper"
    )
    if any(overlay.is_displayed() for overlay in overlays):
        return "empty"

    page_text = driver.execute_script("return document.body?.innerText || '';")
    if NO_RESULTS_TEXT.search(page_text):
        return "empty"

    return False


def collect_oem(driver, wait, oem, pages, saved_articles, saved_oems, stats):
    search_input = wait.until(EC.element_to_be_clickable((By.ID, "part-search-input")))
    search_input.clear()
    search_input.send_keys(oem)
    search_btn = driver.find_element(By.CSS_SELECTOR, 'button[ta-name="search-button"]')
    search_btn.click()
    sleep(3)

    rows_selector = ".ag-center-cols-container .ag-row"
    rows_locator = (By.CSS_SELECTOR, rows_selector)
    try:
        result = wait.until(lambda d: search_result(d, rows_locator))
    except TimeoutException:
        result = search_result(driver, rows_locator)

    if result == "empty":
        stats["no_results"] += 1
        return True
    if not result:
        stats["no_rows"] += 1
        print(f"{oem}: no result rows appeared before the timeout. Moving to the next OEM.", flush=True)
        return False

    articles = []

    for row in result:
        articles.append({
            "row_id": row.get_attribute("row-id"),
            "article": row.find_element(
                By.CSS_SELECTOR, '[col-id="articleNo"]'
            ).text,
            "description": row.find_element(
                By.CSS_SELECTOR, '[col-id="description"]'
            ).text,
            "status": row.find_element(
                By.CSS_SELECTOR, '[col-id="stateText"]'
            ).text
        })

    for article in articles:
        row_id = article["row_id"]
        number = article["article"]
        json_path = pages / f"{number}.json"

        if json_path in saved_articles:
            stats["articles_skipped"] += 1
            continue

        selector = f'[row-id="{row_id}"] [col-id="articleNo"] a'

        link = wait.until(
            EC.element_to_be_clickable((By.CSS_SELECTOR, selector))
        )

        driver.execute_script("arguments[0].click();", link)

        info_btn = wait.until(
            EC.element_to_be_clickable((
                By.XPATH,
                "//*[normalize-space(text())='Article information...']"
            ))
        )

        driver.execute_script("arguments[0].click();", info_btn)
        sleep(5)
        wait.until(EC.staleness_of(link))

        data = {
            "article": number,
            "description": article["description"],
            "status": article["status"],
            "criteria": get_criteria(driver),
            "images": get_image(driver, number),
            "oe_numbers": get_oe_numbers(driver, wait),
            "vehicles": get_vehicles(driver, wait)
        }

        (pages / f"{number}.html").write_text(driver.page_source, encoding="utf-8")
        write_json(json_path, data)
        saved_articles.add(json_path)
        saved_oems.update(get_saved_oems(data))
        stats["articles_saved"] += 1

        driver.back()

        wait.until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, rows_selector)
            )
        )

    return True


def close_browser(driver):
    if driver is not None:
        try:
            driver.quit()
        except (WebDriverException, OSError):
            pass


def main():
    started = monotonic()
    stats = Counter()
    pages = Path("pages")
    saved_articles = set()
    saved_oems = set()
    for path in pages.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            stats["unreadable_files"] += 1
            continue
        if isinstance(data, dict):
            saved_articles.add(path)
            saved_oems.update(get_saved_oems(data))

    checkpoint_path = Path(".arnott-progress.json")
    progress = {}
    if checkpoint_path.exists():
        progress = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    completed = set(progress.get("completed", []))
    unfinished = set(progress.get("unfinished", []))
    pending = progress.get("pending")
    oems = Path("oems.txt").read_text(encoding="utf-8-sig").splitlines()
    if pending:
        oems.sort(key=lambda line: line.strip().upper() != pending)
    seen = set()
    driver = None
    try:
        for line in oems:
            oem = line.strip()
            if not oem:
                continue

            key = oem.upper()
            if key in seen:
                stats["duplicates"] += 1
                continue
            seen.add(key)

            if key in completed:
                stats["completed_skipped"] += 1
                continue
            if key in saved_oems and key != pending and key not in unfinished:
                stats["oems_skipped"] += 1
                continue

            write_json(checkpoint_path, {
                "completed": sorted(completed), "unfinished": sorted(unfinished), "pending": key
            })
            stats["attempted"] += 1
            finished = False
            for attempt in range(MAX_RETRIES + 1):
                try:
                    if driver is None:
                        options = Options()
                        options.add_argument("--headless=new")
                        options.add_argument("--window-size=1440,1000")
                        driver = webdriver.Chrome(options=options)
                        driver.set_page_load_timeout(30)
                        driver.get(HOME_URL)
                        wait = WebDriverWait(driver, 15)
                        wait.until(EC.element_to_be_clickable((
                            By.ID, "ppms_cm_agree-to-all"
                        ))).click()
                        pages.mkdir(exist_ok=True)
                    else:
                        driver.get(HOME_URL)

                    finished = collect_oem(driver, wait, oem, pages, saved_articles, saved_oems, stats)
                except Exception as error:
                    close_browser(driver)
                    driver = None
                    message = error.msg if isinstance(error, WebDriverException) else str(error)
                    detail = (message or "").strip().splitlines()
                    reason = type(error).__name__
                    if detail:
                        reason += f": {detail[0]}"
                    if attempt == MAX_RETRIES:
                        stats["failed"] += 1
                        print(f"{oem}: failed after {attempt + 1} attempts ({reason}). Moving to the next OEM.", flush=True)
                        break
                    stats["retries"] += 1
                    print(f"{oem}: {reason}. Restarting Chrome for retry {attempt + 1}/{MAX_RETRIES}.", flush=True)
                    sleep(2 ** attempt)
                else:
                    break

            if finished:
                completed.add(key)
                unfinished.discard(key)
                stats["completed"] += 1
            else:
                unfinished.add(key)
            pending = None
            write_json(checkpoint_path, {
                "completed": sorted(completed), "unfinished": sorted(unfinished), "pending": pending
            })
    finally:
        close_browser(driver)
        print(
            f"OEMs: {stats['attempted']} attempted, {stats['completed']} finished "
            f"({stats['no_results']} with no results), {stats['no_rows']} without a confirmed outcome, "
            f"{stats['failed']} failed, {stats['retries']} retries."
        )
        print(
            f"Skipped OEMs: {stats['completed_skipped']} previously searched, "
            f"{stats['oems_skipped']} already saved, {stats['duplicates']} duplicates."
        )
        print(
            f"Articles: {stats['articles_saved']} saved, {stats['articles_skipped']} saved article skips. "
            f"Elapsed: {monotonic() - started:.1f}s."
        )
        if stats["unreadable_files"]:
            print(f"Could not read {stats['unreadable_files']} saved JSON file(s).")


if __name__ == "__main__":
    main()
