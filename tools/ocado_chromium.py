"""Use a temporary Chromium profile for Ocado reads and userscript fixtures."""

import os


def chromium(*, bidi=False):
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service

    options = webdriver.ChromeOptions()
    options.enable_bidi = bidi
    options.binary_location = os.environ.get("CHROMIUM_BINARY", "/usr/lib/chromium/chromium")
    for flag in ("--headless=new", "--disable-dev-shm-usage", "--disable-background-networking", "--no-first-run"):
        options.add_argument(flag)
    service = Service(os.environ.get("CHROMEDRIVER", "/usr/bin/chromedriver"))
    driver = webdriver.Chrome(options=options, service=service)
    driver.set_script_timeout(150)
    driver.set_page_load_timeout(90)
    return driver
