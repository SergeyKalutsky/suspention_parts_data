import sys
from pathlib import Path
from time import sleep

from selenium import webdriver
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collection_run import CollectionRun, write_atomic
from parser import capture_outcome, extract


ROOT = Path(__file__).resolve().parent


def saved_status(path):
    try:
        rows, _ = extract(path)
        return capture_outcome(rows)[0]
    except (OSError, ValueError):
        return "unconfirmed"


def main():
    numbers = [line.strip() for line in (ROOT / "articles.txt").read_text(encoding="utf-8-sig").splitlines()
               if line.strip()]
    articles = list(dict.fromkeys(numbers))
    pages = ROOT / "pages"
    pages.mkdir(exist_ok=True)
    saved = {article: saved_status(pages / f"{article}.html") for article in articles}
    pending = [article for article in articles if saved[article] != "matched"]
    options = Options()
    options.add_argument("--start-maximized")
    with CollectionRun(ROOT / "results", "Voltage", pending, skipped=len(articles) - len(pending),
                       duplicates=len(numbers) - len(articles), unit="article") as run:
        if not pending:
            return 0
        with webdriver.Chrome(options=options) as browser:
            browser.set_page_load_timeout(30)
            for article in pending:
                run.begin(article)
                try:
                    browser.get("https://voltag.ru/catalog")
                    search_input = browser.find_element(By.ID, "header_search_input")
                    search_input.clear()
                    search_input.send_keys(article)
                    browser.find_element(By.ID, "header_search_button").click()
                    sleep(3)
                    capture = pages / f"{article}.html"
                    html = browser.page_source
                    rows, _ = extract(capture, html=html)
                    status, detail = capture_outcome(rows)
                    if status != "unconfirmed" or saved[article] != "review":
                        write_atomic(capture, html.encode("utf-8"))
                except (WebDriverException, OSError, ValueError) as error:
                    run.record("failed", detail=run.failure(error, browser=browser))
                    continue
                run.record(status, articles=len(rows["products"]), detail=detail)
    return int(bool(run.counts["failed"] or run.counts["unconfirmed"]))


if __name__ == "__main__":
    sys.exit(main())
