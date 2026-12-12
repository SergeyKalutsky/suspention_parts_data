import sys
from pathlib import Path
from time import sleep

from selenium import webdriver
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collection_run import CollectionRun
from parser import capture_outcome, extract


ROOT = Path(__file__).resolve().parent


def main():
    numbers = [line.strip() for line in (ROOT / "articles.txt").read_text(encoding="utf-8-sig").splitlines()
               if line.strip()]
    articles = list(dict.fromkeys(numbers))
    pages = ROOT / "pages"
    pages.mkdir(exist_ok=True)
    options = Options()
    options.add_argument("--start-maximized")
    with CollectionRun(ROOT / "results", "Voltage", articles,
                       duplicates=len(numbers) - len(articles), unit="article") as run:
        if not articles:
            return 0
        with webdriver.Chrome(options=options) as browser:
            browser.set_page_load_timeout(30)
            for article in articles:
                run.begin(article)
                try:
                    browser.get("https://voltag.ru/catalog")
                    search_input = browser.find_element(By.ID, "header_search_input")
                    search_input.clear()
                    search_input.send_keys(article)
                    browser.find_element(By.ID, "header_search_button").click()
                    sleep(3)
                    capture = pages / f"{article}.html"
                    capture.write_text(browser.page_source, encoding="utf-8")
                    rows, _ = extract(capture)
                except (WebDriverException, OSError, ValueError) as error:
                    run.record("failed", detail=run.failure(error, browser=browser))
                    continue
                status, detail = capture_outcome(rows)
                run.record(status, articles=len(rows["products"]), detail=detail)
    return int(bool(run.counts["failed"] or run.counts["unconfirmed"]))


if __name__ == "__main__":
    sys.exit(main())
