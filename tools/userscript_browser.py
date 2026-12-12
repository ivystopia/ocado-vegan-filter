"""Clean, disposable browsers shared by userscript tests and measurements."""

import os

from selenium import webdriver
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from ocado_chromium import chromium

BROWSERS = ("firefox", "chromium")


def headless_browser(browser, *, bidi=False):
    if browser == "chromium":
        return chromium(bidi=bidi)
    if browser != "firefox":
        raise ValueError(f"Unsupported browser: {browser}")
    options = webdriver.FirefoxOptions()
    options.add_argument("-headless")
    options.enable_bidi = bidi
    if binary := os.environ.get("FIREFOX_BINARY"):
        options.binary_location = binary
    return webdriver.Firefox(options=options)


def wait_for_products(driver):
    # Ocado virtualises the grid. Its first batch can be small and include
    # dozens of empty placeholders, so wait for an actual product link.
    WebDriverWait(driver, 40).until(
        lambda d: d.find_elements(By.CSS_SELECTOR, '.product-card-container a[href*="/products/"]')
    )


def decline_advertising_cookies(driver):
    """Dismiss the fresh-profile overlay that intercepts clicks and scrolling."""
    try:
        button = WebDriverWait(driver, 8).until(
            lambda d: next(
                (
                    b
                    for b in d.find_elements(By.CSS_SELECTOR, "button.ot-decline-ads, button#onetrust-reject-all-handler")
                    if b.is_displayed() and b.text.strip().lower() == "decline advertising cookies"
                ),
                False,
            )
        )
    except TimeoutException:
        return
    button.click()
    WebDriverWait(driver, 10).until(
        lambda d: not any(e.is_displayed() for e in d.find_elements(By.CSS_SELECTOR, ".onetrust-pc-dark-filter"))
    )
