from time import sleep
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options

options = Options()
options.add_argument("--start-maximized")

with open('articles.txt', 'r') as file:
    arts = [line.strip() for line in file.readlines()]

driver = webdriver.Chrome(options=options)
driver.get("https://voltag.ru/catalog")

i = 0
for art in arts:
    search_input = driver.find_element(By.ID, "header_search_input")
    search_input.clear()
    search_input.send_keys(art)

    search_btn = driver.find_element(By.ID, "header_search_button")
    search_btn.click()

    with open(f"pages/{art}.html", "w", encoding="utf-8") as f:
        sleep(3)
        f.write(driver.page_source)


input("Press Enter to close...")
driver.quit()