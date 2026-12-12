#!/usr/bin/env python3
"""Smoke-test the Ocado Vegan Filter userscript against real and fixture DOMs."""

from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
import unittest
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import userscript_browser  # noqa: E402

USERSCRIPT = ROOT / "ocado-vegan-filter.user.js"
PROMOTIONS_URL = "https://www.ocado.com/promotions?source=header%20button"
ADDITIONAL_VEGAN_SEARCH_URL = "https://www.ocado.com/search?q=Kuhne%20Gherkins"
OFFICIAL_VEGAN_IDS = {
    "369202011",
}
MANUFACTURER_OR_NAME_VEGAN_IDS = {
    "511102011",
    "577028011",
    "601607011",
    "652775011",
    "652776011",
    "672727011",
    "679700011",
    "666687011",
}
INGREDIENTS_VEGAN_IDS = {
    "517986011",
    "624307011",
}
KNOWN_NON_VEGAN_IDS = {
    "17959011",
}
MUTED_PROMOTION_RGB = "rgb(101, 67, 72)"


def headless_browser() -> webdriver.Remote:
    return userscript_browser.headless_browser(os.environ.get("OCADO_TEST_BROWSER", "firefox"))


def userscript() -> str:
    return USERSCRIPT.read_text()


def extract_userscript_id_set(constant_name: str) -> set[str]:
    match = re.search(
        rf"const\s+{re.escape(constant_name)}\s*=\s*new\s+Set\(\s*`(?P<body>.*?)`\s*"
        r"\.trim\(\)\s*\.split\(\s*/\\s\+/\s*\)\s*,?\s*\)",
        userscript(),
        flags=re.S,
    )
    assert match, f"{constant_name} was not found in userscript"
    return set(re.findall(r"\b\d+\b", match.group("body")))


def userscript_source_test() -> None:
    assert "// @name        Ocado Vegan Filter" in userscript()
    assert re.search(r"(?m)^// @version\s+\d+\.\d+\.\d+$", userscript())
    assert "// @inject-into page" in userscript()

    official_ids = extract_userscript_id_set("OFFICIAL_VEGAN_PRODUCT_IDS")
    manufacturer_or_name_ids = extract_userscript_id_set("MANUFACTURER_OR_NAME_VEGAN_PRODUCT_IDS")
    ingredients_ids = extract_userscript_id_set("INGREDIENTS_VEGAN_PRODUCT_IDS")
    known_non_vegan_ids = extract_userscript_id_set("KNOWN_NON_VEGAN_PRODUCT_IDS")

    assert OFFICIAL_VEGAN_IDS <= official_ids
    assert MANUFACTURER_OR_NAME_VEGAN_IDS <= manufacturer_or_name_ids
    assert INGREDIENTS_VEGAN_IDS <= ingredients_ids
    assert KNOWN_NON_VEGAN_IDS <= known_non_vegan_ids
    assert not (official_ids | manufacturer_or_name_ids | ingredients_ids) & known_non_vegan_ids
    assert "const MANUFACTURER_VEGAN_PRODUCT_IDS" not in userscript()
    print("userscript source test passed")


def assert_card_state(rows: dict[str, dict[str, object]], card_id: str, *, muted: bool, label: str = "", check_link_target: bool = True) -> None:
    row = rows[card_id]
    if muted:
        assert row["buttonText"] == label, row
        assert row["buttonVisuallyMarked"] is True, row
        assert row["buttonDisabled"] is False, row
        assert row["mutedClass"] is True, row
        assert row["imageOpacity"] == "0.42", row
        assert row["imagePointerEvents"] == "none", row
        if check_link_target:
            assert row["imagePointTag"] == "A", row
        assert_zero_saturation_filter(row["imageFilter"], row)
        return

    assert row["buttonText"] == "Add", row
    assert row["buttonVisuallyMarked"] is False, row
    assert row["buttonDisabled"] is False, row
    assert row["mutedClass"] is False, row
    assert row["imageOpacity"] == "1", row
    assert row["imagePointerEvents"] != "none", row
    assert row["imageFilter"] == "none", row


def assert_zero_saturation_filter(value: object, row: object) -> None:
    css_filter = str(value)
    assert "saturate(0)" in css_filter, row
    assert "grayscale(1)" in css_filter or "grayscale(100%)" in css_filter, row


def fixture_smoke_test() -> None:
    html = """<!doctype html><html><body>
      <script>
        window.unknownAddClicks = 0;
        window.unknownImageClicks = 0;
        window.__INITIAL_STATE__ = {
          data: {
            products: {
              "430f643f-01fa-43e0-98bd-a0db2d9c7e0f": {
                retailerProductId: "999998011",
                name: "Synthetic Hydration Vegan Product",
                attributes: [
                  {icon: "freezable", label: "Suitable for freezing"},
                  {icon: "lactoseFree", label: "Lactose Free"},
                  {icon: "vegetarian", label: "Vegetarian"},
                  {icon: "glutenFree", label: "Gluten Free"},
                  {icon: "wheatFree", label: "Wheat Free"},
                  {icon: "vegan", label: "Vegan"}
                ]
              },
              "65ae304a-a28a-4019-bf00-c2bd4b963427": {
                retailerProductId: "999997011",
                name: "Synthetic Late Hydration Product",
                attributes: [
                  {icon: "vegetarian", label: "Vegetarian"}
                ]
              }
            }
          }
        };
      </script>
      <button data-test="fop-controls-show-alternatives-button" class="ocado-oos-button">Show alternatives</button>
      <article class="product-card-container" id="ready">
        <a href="https://www.ocado.com/products/squeaky-bean-ready-to-eat-marinated-chicken-style-pieces-kick-of-tikka/601607011"><img></a>
        <button data-test="counter-button" aria-label="Add Squeaky Bean Ready To Eat Marinated Chicken Style Pieces">Add</button>
      </article>
      <article class="product-card-container" id="ready-hyphen">
        <a href="https://www.ocado.com/products/squeaky-bean-ready-to-eat-marinated-chicken-style-pieces-kick-of-tikka-601607011"><img></a>
        <button data-test="counter-button" aria-label="Add Squeaky Bean Ready To Eat Marinated Chicken Style Pieces">Add</button>
      </article>
      <article class="product-card-container" id="cajun">
        <a href="https://www.ocado.com/products/squeaky-bean-chargrilled-cajun-mini-fillets/577028011"><img></a>
        <button data-test="counter-button" aria-label="Add Squeaky Bean Chargrilled Cajun Mini Fillets">Add</button>
      </article>
      <article class="product-card-container" id="cajun-hyphen">
        <a href="https://www.ocado.com/products/squeaky-bean-chargrilled-cajun-mini-fillets-577028011"><img></a>
        <button data-test="counter-button" aria-label="Add Squeaky Bean Chargrilled Cajun Mini Fillets">Add</button>
      </article>
      <article class="product-card-container" id="official">
        <a href="https://www.ocado.com/products/example-vegan-999999011"><img></a>
        <svg id="vegan"></svg>
        <button data-test="counter-button" aria-label="Add Official Vegan">Add</button>
      </article>
      <article class="product-card-container" id="unowned-native-opacity">
        <a href="https://www.ocado.com/products/unowned-native-opacity-999996011"><img src="data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=" style="opacity: 0.42"></a>
        <svg id="vegan"></svg>
        <button data-test="counter-button" aria-label="Add Unowned Native Opacity">Add</button>
      </article>
      <article class="product-card-container" id="known-nonvegan-overrides-official">
        <a href="https://www.ocado.com/products/example-live-vegan-17959011"><img></a>
        <svg id="vegan"></svg>
        <button data-test="counter-button" aria-label="Add Example Live Vegan">Add</button>
      </article>
      <article class="product-card-container" id="official-hidden-icon">
        <a href="https://www.ocado.com/products/itsu-vegetable-fusion-gyoza/369202011">itsu vegetable fusion gyoza<img></a>
        <svg data-test="product-card-lifestyle-freezable"></svg>
        <svg data-test="product-card-lifestyle-vegetarian"></svg>
        <svg data-test="product-card-lifestyle-microwavable"></svg>
        <svg data-test="product-card-lifestyle-frozen"></svg>
        <button data-test="counter-button" aria-label="Add itsu vegetable fusion gyoza">Add</button>
      </article>
      <article class="product-card-container" id="name-vegan">
        <a href="https://www.ocado.com/products/i-am-nut-ok-bluffalo-notzarella-vegan-mozzarella/634291011">I AM NUT OK Bluffalo Notzarella - Vegan Mozzarella<img></a>
        <button data-test="counter-button" aria-label="Add I AM NUT OK Bluffalo Notzarella - Vegan Mozzarella">Add</button>
      </article>
      <article class="product-card-container" id="hydration-vegan">
        <a href="https://www.ocado.com/products/synthetic-hydration-vegan-product/999998011">Synthetic Hydration Vegan Product<img></a>
        <svg data-test="product-card-lifestyle-freezable"></svg>
        <svg data-test="product-card-lifestyle-lactoseFree"></svg>
        <svg data-test="product-card-lifestyle-vegetarian"></svg>
        <svg data-test="product-card-lifestyle-glutenFree"></svg>
        <button data-test="counter-button" aria-label="Add Synthetic Hydration Vegan Product">Add</button>
      </article>
      <article class="product-card-container" id="late-hydration-vegan">
        <a href="https://www.ocado.com/products/synthetic-late-hydration-product/999997011">Synthetic Late Hydration Product<img></a>
        <button data-test="counter-button" aria-label="Add Synthetic Late Hydration Product">Add</button>
      </article>
      <article class="product-card-container ocado-vegan-filter-muted" id="stale-vegan">
        <a href="https://www.ocado.com/products/violife-non-dairy-cheese-alternative-slices/315701011">Violife Non-Dairy Cheese Alternative Slices<img
          src="data:image/png;base64,stale"
          data-ocado-vegan-filter-grayscale-source="https://www.ocado.com/images-v3/example/original.webp"
          data-ocado-vegan-filter-original-srcset="https://www.ocado.com/images-v3/example/100x100.webp 100w, https://www.ocado.com/images-v3/example/200x200.webp 200w"
          data-ocado-vegan-filter-original-sizes="(max-width: 36em) 100px, 175px"
          style="filter: grayscale(100%) saturate(0) !important; opacity: 0.42 !important; animation: none !important; pointer-events: none !important; transition: none !important;"
        ></a>
        <button data-test="counter-button" aria-label="Add Violife Non-Dairy Cheese Alternative Slices">Add</button>
      </article>
      <article class="product-card-container" id="ingredients-beans">
        <a href="https://www.ocado.com/products/m-s-extra-fine-beans/517986011">M&amp;S Extra Fine Beans<img></a>
        <button data-test="counter-button" aria-label="Add M&S Extra Fine Beans">Add</button>
      </article>
      <article class="product-card-container" id="ingredients-pasta">
        <a href="https://www.ocado.com/products/rummo-spaghetti-pasta-no-3/624307011">Rummo Spaghetti Pasta No.3<img></a>
        <button data-test="counter-button" aria-label="Add Rummo Spaghetti Pasta No.3">Add</button>
      </article>
      <article class="product-card-container" id="features-gherkins">
        <a href="https://www.ocado.com/products/kuhne-gherkins/511102011">Kuhne Gherkins<img></a>
        <button data-test="counter-button" aria-label="Add Kuhne Gherkins">Add</button>
      </article>
      <article class="product-card-container" id="unknown">
        <a href="https://www.ocado.com/products/mcvities-penguin-orange-biscuit-bars-multipack-123456789" onclick="window.unknownImageClicks += 1; event.preventDefault();"><img style="display: block; width: 100px; height: 100px;"></a>
        <span data-test="fop-offer-text" style="color: rgb(169, 0, 22)">Half price</span>
        <span class="_text--promotion_fixture" style="color: rgb(169, 0, 22)">£1.00 per pack</span>
        <span data-test="fop-price" class="_display--promotion_fixture" style="color: rgb(169, 0, 22)">£1.00</span>
        <svg data-test="fop-offer-icon" style="fill: rgb(169, 0, 22)"></svg>
        <button data-test="counter-button" aria-label="Add McVitie's Penguin Orange Biscuit Bars Multipack" onclick="window.unknownAddClicks += 1">Add</button>
      </article>
      <article class="product-card-container" id="known-nonvegan">
        <a href="https://www.ocado.com/products/example-known-nonvegan-17959011"><img style="display: block; width: 100px; height: 100px;"></a>
        <button data-test="counter-button" aria-label="Add Example Known Nonvegan">Add</button>
      </article>
      <article class="product-card-container" id="load-mutation-source">
        <a href="https://www.ocado.com/products/load-mutation-source-123456780"><img src="blob:null/ocado-vegan-filter-test"></a>
        <button data-test="counter-button" aria-label="Add Load Mutation Source">Add</button>
      </article>
    </body></html>"""

    driver = headless_browser()
    try:
        driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
        driver.execute_script(
            """
            window.ocadoTestAnimationFrameCount = 0;
            window.ocadoTestNativeRequestAnimationFrame = window.requestAnimationFrame.bind(window);
            window.requestAnimationFrame = callback => window.ocadoTestNativeRequestAnimationFrame(timestamp => {
              window.ocadoTestAnimationFrameCount += 1;
              return callback(timestamp);
            });
            """
        )
        driver.execute_script(
            """
            document.querySelector('#load-mutation-source img').addEventListener('load', () => {
              document.body.insertAdjacentHTML('beforeend', `
                <article class="product-card-container" id="card-added-during-image-load">
                  <a href="https://www.ocado.com/products/card-added-during-image-load-123456781"><img></a>
                  <button data-test="counter-button" aria-label="Add Card Added During Image Load">Add</button>
                </article>
              `);
            }, { once: true });
            """
        )
        driver.execute_script(userscript())
        wait = WebDriverWait(driver, 5)
        wait.until(lambda d: d.execute_script("return getComputedStyle(document.querySelector('#unknown img')).opacity") == "0.42")
        driver.find_element(By.CSS_SELECTOR, "#unknown button").click()
        driver.find_element(By.CSS_SELECTOR, "#unknown a").click()
        hover_labels = {}
        for card_id, prefix, label in [("unknown", "unknown", "Unknown vegan"), ("known-nonvegan", "knownNonvegan", "Not vegan")]:
            button = driver.find_element(By.CSS_SELECTOR, f"#{card_id} button")
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", button)
            ActionChains(driver).move_to_element(button).perform()
            wait.until(lambda d: button.text == "Add anyway")
            hover_labels[prefix + "HoverText"] = button.text
            link = driver.find_element(By.CSS_SELECTOR, "#unknown a")
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", link)
            ActionChains(driver).move_to_element(link).perform()
            wait.until(lambda d: button.text == label)
            hover_labels[prefix + "LeaveText"] = button.text
        rows = driver.execute_script(
            """
            const {unknownHoverText, unknownLeaveText, knownNonveganHoverText, knownNonveganLeaveText} = arguments[0];
            return Object.fromEntries(['ready', 'ready-hyphen', 'cajun', 'cajun-hyphen', 'official', 'unowned-native-opacity', 'known-nonvegan-overrides-official', 'official-hidden-icon', 'name-vegan', 'hydration-vegan', 'late-hydration-vegan', 'stale-vegan', 'ingredients-beans', 'ingredients-pasta', 'features-gherkins', 'unknown', 'known-nonvegan'].map(id => {
              const card = document.getElementById(id);
              const button = card.querySelector('button');
              const img = card.querySelector('img');
              const offerText = card.querySelector('[data-test="fop-offer-text"]');
              const offerUnitPrice = card.querySelector('[class*="_text--promotion_"]');
              const offerPrice = card.querySelector('[data-test="fop-price"]');
              const offerIcon = card.querySelector('[data-test="fop-offer-icon"]');
              return [id, {
                buttonText: button.textContent.trim(),
                buttonClassName: button.className,
                buttonVisuallyMarked: button.classList.contains('ocado-vegan-filter-muted-add'),
                buttonDisabled: Boolean(button.disabled),
                buttonBackground: getComputedStyle(button).backgroundColor,
                buttonColor: getComputedStyle(button).color,
                mutedClass: card.classList.contains('ocado-vegan-filter-muted'),
                imageOpacity: getComputedStyle(img).opacity,
                imageFilter: getComputedStyle(img).filter,
                imagePointerEvents: getComputedStyle(img).pointerEvents,
                imageSrc: img.getAttribute('src') || '',
                imageSrcset: img.getAttribute('srcset') || '',
                imageDataset: {...img.dataset},
                imagePointTag: document.elementFromPoint(
                  img.getBoundingClientRect().left + img.getBoundingClientRect().width / 2,
                  img.getBoundingClientRect().top + img.getBoundingClientRect().height / 2
                )?.tagName || null,
                offerColor: offerText && getComputedStyle(offerText).color,
                offerUnitPriceColor: offerUnitPrice && getComputedStyle(offerUnitPrice).color,
                offerPriceColor: offerPrice && getComputedStyle(offerPrice).color,
                offerIconFill: offerIcon && getComputedStyle(offerIcon).fill,
                unknownHoverText,
                unknownLeaveText,
                knownNonveganHoverText,
                knownNonveganLeaveText,
              }];
            }));
            """,
            hover_labels,
        )
        click_counts = driver.execute_script("return {add: window.unknownAddClicks, image: window.unknownImageClicks};")
        time.sleep(0.15)
        idle_frame_count = driver.execute_script("return window.ocadoTestAnimationFrameCount;")
        time.sleep(0.25)
        settled_frame_count = driver.execute_script("return window.ocadoTestAnimationFrameCount;")
        driver.execute_script(
            """
            window.ocadoTestRepeatedMutationCount = 0;
            window.ocadoTestRepeatedMutations = [];
            window.ocadoTestRepeatedMutationObserver = new MutationObserver(mutations => {
              window.ocadoTestRepeatedMutationCount += mutations.length;
              window.ocadoTestRepeatedMutations.push(...mutations.map(mutation => ({
                attributeName: mutation.attributeName,
                target: mutation.target.id || mutation.target.tagName,
                type: mutation.type,
              })));
            });
            window.ocadoTestRepeatedMutationObserver.observe(document.querySelector('#unknown'), {
              attributes: true,
              childList: true,
              subtree: true,
            });
            """
        )
        driver.execute_script("document.querySelector('#unknown').classList.add('external-page-update');")
        wait.until(lambda d: d.execute_script("return window.ocadoTestAnimationFrameCount;") > settled_frame_count)
        external_update_frame_count = driver.execute_script("return window.ocadoTestAnimationFrameCount;")
        time.sleep(0.25)
        final_frame_count = driver.execute_script("return window.ocadoTestAnimationFrameCount;")
        repeated_mutation_count = driver.execute_script("return window.ocadoTestRepeatedMutationCount;")
        repeated_mutations = driver.execute_script("return window.ocadoTestRepeatedMutations;")
        driver.execute_script(
            """
            window.__INITIAL_STATE__.data.products['65ae304a-a28a-4019-bf00-c2bd4b963427'].attributes = [
              {icon: 'vegan', label: 'Vegan'}
            ];
            document.querySelector('#late-hydration-vegan').classList.add('hydration-updated');
            """
        )
        wait.until(
            lambda d: d.execute_script(
                "return document.querySelector('#late-hydration-vegan button').textContent.trim() === 'Add' && !document.querySelector('#late-hydration-vegan').classList.contains('ocado-vegan-filter-muted');"
            )
        )
        driver.execute_script(
            """
            window.ocadoTestRepeatedMutationObserver.disconnect();
            document.querySelector('#unknown button').textContent = 'Add';
            document.querySelector('#unknown img').style.setProperty('opacity', '1', 'important');
            """
        )
        wait.until(
            lambda d: d.execute_script(
                "return document.querySelector('#unknown button').textContent.trim() === 'Unknown vegan' && getComputedStyle(document.querySelector('#unknown img')).opacity === '0.42';"
            )
        )
        driver.execute_script("document.querySelector('#load-mutation-source img').dispatchEvent(new Event('load')); ")
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "#card-added-during-image-load")))
        wait.until(
            lambda d: d.execute_script(
                "return document.querySelector('#card-added-during-image-load').classList.contains('ocado-vegan-filter-muted') && document.querySelector('#card-added-during-image-load button').textContent.trim() === 'Unknown vegan';"
            )
        )
    finally:
        driver.quit()

    for card_id in [
        "ready",
        "ready-hyphen",
        "cajun",
        "cajun-hyphen",
        "official",
        "official-hidden-icon",
        "name-vegan",
        "hydration-vegan",
        "stale-vegan",
        "ingredients-beans",
        "ingredients-pasta",
        "features-gherkins",
    ]:
        assert_card_state(rows, card_id, muted=False)
    assert rows["stale-vegan"]["imageSrc"] == "https://www.ocado.com/images-v3/example/original.webp", rows["stale-vegan"]
    assert rows["stale-vegan"]["imageSrcset"].startswith("https://www.ocado.com/images-v3/example/100x100.webp"), rows["stale-vegan"]
    assert "ocadoVeganFilterGrayscaleSource" not in rows["stale-vegan"]["imageDataset"], rows["stale-vegan"]
    assert rows["unowned-native-opacity"]["buttonText"] == "Add", rows["unowned-native-opacity"]
    assert rows["unowned-native-opacity"]["imageOpacity"] == "0.42", rows["unowned-native-opacity"]
    assert rows["unowned-native-opacity"]["imageSrc"] == "data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=", rows["unowned-native-opacity"]
    assert_card_state(rows, "unknown", muted=True, label="Unknown vegan")
    assert_card_state(rows, "late-hydration-vegan", muted=True, label="Unknown vegan", check_link_target=False)
    assert_card_state(rows, "known-nonvegan", muted=True, label="Not vegan", check_link_target=False)
    assert_card_state(rows, "known-nonvegan-overrides-official", muted=True, label="Not vegan", check_link_target=False)
    assert click_counts == {"add": 1, "image": 1}, click_counts
    assert rows["unknown"]["unknownHoverText"] == "Add anyway", rows["unknown"]
    assert rows["unknown"]["unknownLeaveText"] == "Unknown vegan", rows["unknown"]
    assert rows["known-nonvegan"]["knownNonveganHoverText"] == "Add anyway", rows["known-nonvegan"]
    assert rows["known-nonvegan"]["knownNonveganLeaveText"] == "Not vegan", rows["known-nonvegan"]
    assert rows["unknown"]["buttonBackground"] == "rgb(233, 228, 237)", rows["unknown"]
    assert rows["unknown"]["buttonColor"] == "rgb(46, 0, 77)", rows["unknown"]
    assert rows["unknown"]["offerColor"] == MUTED_PROMOTION_RGB, rows["unknown"]
    assert rows["unknown"]["offerUnitPriceColor"] == MUTED_PROMOTION_RGB, rows["unknown"]
    assert rows["unknown"]["offerPriceColor"] == MUTED_PROMOTION_RGB, rows["unknown"]
    assert rows["unknown"]["offerIconFill"] == MUTED_PROMOTION_RGB, rows["unknown"]
    assert settled_frame_count == idle_frame_count, (idle_frame_count, settled_frame_count)
    assert external_update_frame_count == settled_frame_count + 1, (settled_frame_count, external_update_frame_count)
    assert final_frame_count == external_update_frame_count, (external_update_frame_count, final_frame_count)
    assert repeated_mutation_count == 1, repeated_mutations
    print("fixture smoke test passed")


def malformed_hydration_smoke_test() -> None:
    html = """<!doctype html><script>
      window.__INITIAL_STATE__={products:[
        {retailerProductId:'999880011',attributes:{vegan:true}},
        {retailerProductId:'999880012',attributes:[null,17,{icon:'vegan'}]}
      ]};</script>
      <article class="product-card-container" id="bad"><a href="https://www.ocado.com/products/999880011">Malformed</a>
        <button data-test="counter-button" aria-label="Add malformed">Add</button></article>
      <article class="product-card-container" id="good"><a href="https://www.ocado.com/products/999880012">Tagged</a>
        <button data-test="counter-button" aria-label="Add tagged">Add</button></article>
      <article class="product-card-container" id="milk"><a href="https://www.ocado.com/products/17959011">Milk</a>
        <button data-test="counter-button" aria-label="Add milk">Add</button></article>"""
    driver = headless_browser()
    try:
        driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
        driver.execute_script(userscript())
        wait = WebDriverWait(driver, 5)
        wait.until(lambda d: d.execute_script("return document.querySelector('#milk button').textContent") == "Not vegan")
        assert driver.execute_script("return document.querySelector('#bad button').textContent") == "Unknown vegan"
        assert driver.execute_script("return document.querySelector('#good button').textContent") == "Add"
    finally:
        driver.quit()
    print("malformed hydration smoke test passed")


def reused_counter_smoke_test() -> None:
    html = """<!doctype html><article class="product-card-container">
      <a href="https://www.ocado.com/products/999880011">Sample</a>
      <button class="native-button" data-test="counter-button" aria-label="Add sample">Add</button>
    </article>"""
    driver = headless_browser()
    try:
        driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
        driver.execute_script("window.originalButton=document.querySelector('button');window.clicks=0;originalButton.addEventListener('click',()=>window.clicks++);")
        driver.execute_script(userscript())
        wait = WebDriverWait(driver, 5)
        wait.until(lambda d: d.execute_script("return originalButton.textContent") == "Unknown vegan")
        driver.execute_script("""
          originalButton.textContent='+';
          originalButton.setAttribute('aria-label','Increase quantity');
          originalButton.dispatchEvent(new MouseEvent('mouseenter'));
        """)
        wait.until(lambda d: d.execute_script("return !originalButton.classList.contains('ocado-vegan-filter-muted-add')"))
        driver.find_element(By.TAG_NAME, "button").click()
        state = driver.execute_script("return {label:originalButton.textContent,classes:originalButton.className,same:originalButton===document.querySelector('button'),clicks:window.clicks};")
        assert state == {"label": "+", "classes": "native-button", "same": True, "clicks": 1}, state
    finally:
        driver.quit()
    print("reused counter smoke test passed")


def incremental_updates_smoke_test() -> None:
    html = """<!doctype html><header id="header">Header</header><main>
      <article class="product-card-container" id="text">
        <a href="https://www.ocado.com/products/999880011">Sample product</a>
        <span data-test="fop-title">Sample Vegan product</span>
        <button data-test="counter-button" aria-label="Add sample">Add</button>
      </article>
      <article class="product-card-container" id="icon">
        <a href="https://www.ocado.com/products/999880012">Another product</a>
        <svg><use></use></svg><button data-test="counter-button" aria-label="Add another">Add</button>
      </article>
    </main>"""
    source = userscript().replace("  let scheduled = false;", """
      const originalProcessCard = processCard;
      window.auditProcessed = 0;
      processCard = card => { window.auditProcessed++; originalProcessCard(card); };
      let scheduled = false;
    """)
    driver = headless_browser()
    try:
        driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
        driver.execute_script(source)
        wait = WebDriverWait(driver, 5)
        wait.until(lambda d: d.execute_script("return window.auditProcessed") == 2)
        driver.execute_script("document.querySelector('#header').classList.add('updated');")
        time.sleep(0.1)
        assert driver.execute_script("return window.auditProcessed") == 2
        driver.execute_script("document.querySelector('[data-test=fop-title]').firstChild.data = 'Sample product';")
        wait.until(lambda d: d.execute_script("return document.querySelector('#text button').textContent") == "Unknown vegan")
        assert driver.execute_script("return window.auditProcessed") == 3
        driver.execute_script("document.querySelector('use').setAttributeNS('http://www.w3.org/1999/xlink', 'xlink:href', '#vegan');")
        wait.until(lambda d: d.execute_script("return document.querySelector('#icon button').textContent") == "Add")
        assert driver.execute_script("return window.auditProcessed") == 4
        driver.execute_script("document.querySelector('svg').remove();")
        wait.until(lambda d: d.execute_script("return document.querySelector('#icon button').textContent") == "Unknown vegan")
        driver.execute_script("""
          window.__INITIAL_STATE__ = {product: {retailerProductId:'999880012', attributes:[{icon:'vegan'}]}};
          document.querySelector('#header').classList.add('hydrated');
        """)
        wait.until(lambda d: d.execute_script("return document.querySelector('#icon button').textContent") == "Add")
        assert driver.execute_script("return window.auditProcessed") == 7
        driver.execute_script("""
          const template = document.querySelector('#text');
          const fragment = document.createDocumentFragment();
          for (let n=0; n<200; n++) { const card=template.cloneNode(true); card.removeAttribute('id'); fragment.append(card); }
          document.querySelector('main').append(fragment);
        """)
        wait.until(lambda d: d.execute_script("return window.auditProcessed") == 207)
        assert driver.execute_script("return document.querySelectorAll('.product-card-container').length") == 202
    finally:
        driver.quit()
    print("incremental updates smoke test passed")


def image_ownership_smoke_test() -> None:
    html = """<!doctype html><article class="product-card-container">
      <a href="https://www.ocado.com/products/999880011"><img style="width: 40px; opacity: 0.75"></a>
      <button data-test="counter-button" aria-label="Add sample">Add</button>
    </article>"""
    driver = headless_browser()
    try:
        driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
        driver.execute_script(userscript())
        wait = WebDriverWait(driver, 5)
        wait.until(lambda d: d.execute_script("return document.querySelector('article').classList.contains('ocado-vegan-filter-muted')"))
        driver.execute_script(
            """
            const image = document.querySelector('img');
            image.src = 'https://www.ocado.com/images-v3/new-product.webp';
            image.srcset = 'https://www.ocado.com/images-v3/new-product.webp 2x';
            image.sizes = '100px';
            image.style.setProperty('opacity', '0.8', 'important');
            image.style.borderTopWidth = '3px';
            document.querySelector('a').href = 'https://www.ocado.com/products/511102011';
            """
        )
        wait.until(lambda d: d.execute_script("return !document.querySelector('article').classList.contains('ocado-vegan-filter-muted')"))
        state = driver.execute_script(
            """const i=document.querySelector('img');return {
              src:i.getAttribute('src'),srcset:i.getAttribute('srcset'),sizes:i.sizes,
              opacity:i.style.opacity,border:i.style.borderTopWidth,filter:i.style.filter
            };"""
        )
        assert state == {
            "src": "https://www.ocado.com/images-v3/new-product.webp",
            "srcset": "https://www.ocado.com/images-v3/new-product.webp 2x",
            "sizes": "100px", "opacity": "0.8", "border": "3px", "filter": "",
        }, state
    finally:
        driver.quit()
    print("image ownership smoke test passed")


def image_rendering_smoke_test() -> None:
    image_count = 260
    cards = "".join(
        f"""<article class="product-card-container">
          <a href="https://www.ocado.com/products/cache-{800100000 + index}"><img></a>
          <button data-test="counter-button" aria-label="Add cache item {index}">Add</button>
        </article>"""
        for index in range(image_count)
    )
    html = f"<!doctype html><html><body>{cards}</body></html>"
    driver = headless_browser()
    try:
        driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
        driver.execute_script(
            """
            const NativeMap = window.Map;
            const NativeWeakSet = window.WeakSet;
            window.ocadoTestMaps = [];
            window.ocadoTestHydrationWalks = 0;
            window.Map = class extends NativeMap {
              constructor(...args) {
                super(...args);
                window.ocadoTestMaps.push(this);
              }
            };
            window.WeakSet = class extends NativeWeakSet {
              constructor(...args) {
                super(...args);
                window.ocadoTestHydrationWalks += 1;
              }
            };
            """
        )
        driver.execute_async_script(
            """
            const done = arguments[0];
            const images = Array.from(document.querySelectorAll('img'));
            Promise.all(images.map((image, index) => new Promise(resolve => {
              image.onload = resolve;
              image.onerror = resolve;
              const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2"><rect width="2" height="2" fill="rgb(${index % 255},0,0)"/></svg>`;
              image.src = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml' }));
            }))).then(() => {
              window.ocadoTestImageSources = images.map(image => image.src);
              done();
            });
            """
        )
        driver.execute_script(
            "const script = document.createElement('script'); script.textContent = arguments[0]; document.documentElement.append(script);",
            userscript(),
        )
        WebDriverWait(driver, 20).until(
            lambda d: d.execute_script("return document.querySelectorAll('.ocado-vegan-filter-muted').length") == image_count
        )
        cache_state = driver.execute_script(
            """
            return {
              sourcesPreserved: Array.from(document.images).every((image, index) => image.src === window.ocadoTestImageSources[index]),
              canvasCount: document.querySelectorAll('canvas').length,
              converted: document.querySelectorAll('[data-ocado-vegan-filter-grayscale-source]').length,
              failures: document.querySelectorAll('[data-ocado-vegan-filter-grayscale-failed-source]').length,
              hydrationWalks: window.ocadoTestHydrationWalks,
            };
            """
        )
    finally:
        driver.quit()

    assert cache_state == {"sourcesPreserved": True, "canvasCount": 0, "converted": 0, "failures": 0, "hydrationWalks": 1}, cache_state
    print("image rendering smoke test passed")


def collect_rows(driver: webdriver.Remote) -> list[dict[str, object]]:
    return driver.execute_script(
        r"""
        const productIdFromUrl = url => String(url || '').match(/\/products\/(?:[^/?#]*[-/])?(\d+)(?:\/details)?(?:[/?#]|$)/)?.[1] || null;
        const originalPromotionRed = 'rgb(169, 0, 22)';
        const cards = Array.from(document.querySelectorAll('.product-card-container, [data-test^="fop-wrapper:"], [data-testid^="fop-wrapper:"]'))
          .map(el => el.matches('.product-card-container') ? el : el.querySelector('.product-card-container') || el);
        return [...new Set(cards)].map((card, index) => {
          const productLink = card.querySelector('a[href*="/products/"]');
          const img = productLink && productLink.querySelector('img') || card.querySelector('img');
          const button = card.querySelector('button[data-test="counter-button"], button[data-testid="counter-button"]');
          const offerText = card.querySelector('[data-test="fop-offer-text"], [data-testid="fop-offer-text"], [class*="_text--promotion_"], [class*="_display--promotion_"]');
          const offerPrice = card.querySelector('[data-test="fop-price"][class*="promotion"], [data-testid="fop-price"][class*="promotion"], [class*="_display--promotion_"]');
          const offerIcon = card.querySelector('[data-test="fop-offer-icon"], [data-testid="fop-offer-icon"], [data-icon="icon__promotion"]');
          const originalRedElements = Array.from(card.querySelectorAll('[data-test*="offer"], [data-testid*="offer"], [data-test="fop-price"], [data-testid="fop-price"], [data-icon="icon__promotion"], [class*="promotion"]'))
            .flatMap(el => {
              const style = getComputedStyle(el);
              if (style.color !== originalPromotionRed && style.fill !== originalPromotionRed) {
                return [];
              }

              return [{
                tag: el.tagName.toLowerCase(),
                dataTest: el.getAttribute('data-test') || el.getAttribute('data-testid') || '',
                className: String(el.className || '').slice(0, 160),
                color: style.color,
                fill: style.fill,
                text: el.textContent.replace(/\s+/g, ' ').trim().slice(0, 120),
              }];
            });
          const official = Boolean(card.querySelector('[data-test="product-card-lifestyle-vegan"], [data-testid="product-card-lifestyle-vegan"], svg#vegan, svg[data-icon="icon__vegan"]')) ||
            Array.from(card.querySelectorAll('use')).some(use => String(use.getAttribute('href') || use.getAttribute('xlink:href') || '').endsWith('#vegan'));
          return {
            index,
            text: card.textContent.replace(/\s+/g, ' ').trim().slice(0, 320),
            href: productLink && productLink.href,
            id: productIdFromUrl(productLink && productLink.href),
            official,
            mutedClass: card.classList.contains('ocado-vegan-filter-muted'),
            buttonDisabled: Boolean(button && button.disabled),
            buttonVisuallyMarked: Boolean(button && button.classList.contains('ocado-vegan-filter-muted-add')),
            buttonText: button && button.textContent.replace(/\s+/g, ' ').trim(),
            buttonClientWidth: button && button.clientWidth,
            buttonScrollWidth: button && button.scrollWidth,
            imageOpacity: img && getComputedStyle(img).opacity,
            imageFilter: img && getComputedStyle(img).filter,
            imageCurrentSrc: img && (img.currentSrc || img.src),
            grayscaleSource: img && img.dataset.ocadoVeganFilterGrayscaleSource,
            offerColor: offerText && getComputedStyle(offerText).color,
            offerPriceColor: offerPrice && getComputedStyle(offerPrice).color,
            offerIconFill: offerIcon && getComputedStyle(offerIcon).fill,
            originalRedElements,
          };
        // The virtualised grid also has completely empty, off-screen card shells.
        // Keep real cards even if a link, image or button unexpectedly disappears.
        }).filter(row => row.text || row.href || row.buttonText !== null || row.imageCurrentSrc !== null);
        """
    )


def promotions_page_smoke_test() -> None:
    driver = headless_browser()
    try:
        driver.set_window_size(1440, 1050)
        driver.set_page_load_timeout(90)
        driver.get(PROMOTIONS_URL)
        userscript_browser.wait_for_products(driver)
        assert not driver.execute_script("return Boolean(document.querySelector('#ocado-vegan-filter-style'))")
        driver.execute_script(userscript())
        userscript_browser.decline_advertising_cookies(driver)

        rows: list[dict[str, object]] = []
        for _ in range(12):
            time.sleep(0.8)
            rows = collect_rows(driver)
            if (sum(bool(row["mutedClass"] and row["offerColor"]) for row in rows) >= 5
                    and any(row["mutedClass"] and row["offerPriceColor"] for row in rows)):
                break
            driver.execute_script("window.scrollBy(0, Math.max(800, window.innerHeight * 1.4))")
    finally:
        driver.quit()

    muted_rows = [row for row in rows if row["mutedClass"]]
    official_rows = [row for row in rows if row["official"]]

    assert len(rows) >= 5, "Too few real product cards loaded on the promotions page"
    assert muted_rows, "No visually muted non-vegan or unknown products found in loaded promotions slice"

    known_non_vegan_ids = extract_userscript_id_set("KNOWN_NON_VEGAN_PRODUCT_IDS")
    for row in muted_rows[:5]:
        expected_label = "Not vegan" if row["id"] in known_non_vegan_ids else "Unknown vegan"
        assert row["buttonText"] == expected_label, row
        assert row["buttonVisuallyMarked"] is True, row
        assert row["buttonScrollWidth"] <= row["buttonClientWidth"], row
        assert row["buttonDisabled"] is False, row
        assert_zero_saturation_filter(row["imageFilter"], row)
        assert row["imageOpacity"] == "0.42", row
        assert row["grayscaleSource"] is None, row
        assert str(row["imageCurrentSrc"]).startswith("https://"), row

    muted_promotion_rows = [row for row in muted_rows if row["offerColor"]]
    assert muted_promotion_rows, "No muted promotional rows found in loaded promotions slice"
    for row in muted_promotion_rows[:5]:
        assert row["offerColor"] == MUTED_PROMOTION_RGB, row
        if row["offerPriceColor"]:
            assert row["offerPriceColor"] == MUTED_PROMOTION_RGB, row
        if row["offerIconFill"]:
            assert row["offerIconFill"] == MUTED_PROMOTION_RGB, row
        assert row["originalRedElements"] == [], row

    muted_promo_price_rows = [row for row in muted_rows if row["offerPriceColor"]]
    assert muted_promo_price_rows, "No muted promotional price rows found in loaded promotions slice"

    evidence = {
        "loadedCards": len(rows),
        "mutedExamples": [
            {
                "id": row["id"],
                "buttonText": row["buttonText"],
                "imageFilter": row["imageFilter"],
                "offerColor": row["offerColor"],
                "offerPriceColor": row["offerPriceColor"],
                "text": row["text"][:120],
            }
            for row in muted_rows[:3]
        ],
        "officialVeganExamples": [
            {"id": row["id"], "buttonText": row["buttonText"], "text": row["text"][:120]}
            for row in official_rows[:3]
        ],
    }
    print(json.dumps(evidence, indent=2))
    print("promotions page smoke test passed")


def additional_vegan_search_smoke_test() -> None:
    driver = headless_browser()
    try:
        driver.set_page_load_timeout(90)
        wait = WebDriverWait(driver, 90)
        driver.get(ADDITIONAL_VEGAN_SEARCH_URL)
        wait.until(lambda d: d.execute_script("return document.readyState") in ("interactive", "complete"))
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, 'a[href*="/products/kuhne-gherkins/511102011"]')))
        assert not driver.execute_script("return Boolean(document.querySelector('#ocado-vegan-filter-style'))")
        driver.execute_script(userscript())

        target = None
        rows: list[dict[str, object]] = []
        for _ in range(10):
            time.sleep(0.5)
            rows = collect_rows(driver)
            target = next((row for row in rows if row["id"] == "511102011"), None)
            if target and target["buttonText"]:
                break

        assert target, "Kuhne Gherkins was not found in the loaded search results"
    finally:
        driver.quit()

    assert target["buttonText"] == "Add", target
    assert target["buttonDisabled"] is False, target
    assert target["mutedClass"] is False, target
    assert target["imageFilter"] == "none", target
    assert target["imageOpacity"] == "1", target
    print(
        json.dumps(
            {
                "additionalVeganExample": {
                    "id": target["id"],
                    "href": target["href"],
                    "buttonText": target["buttonText"],
                    "visibleOfficialIcon": target["official"],
                    "text": target["text"][:160],
                }
            },
            indent=2,
        )
    )
    print("additional vegan search smoke test passed")


class UserscriptTests(unittest.TestCase):
    def open_grid(self, html):
        driver = headless_browser()
        self.addCleanup(driver.quit)
        page = "<!doctype html><style>body{padding-top:100px}</style>" + html
        driver.get("data:text/html;base64," + base64.b64encode(page.encode()).decode())
        driver.execute_script(userscript())
        self.update_grid(driver)
        return driver

    def update_grid(self, driver, changes=""):
        # Let the observer receive the host write, then wait for the small
        # fixture's scheduled work before checking both changes and no-ops.
        driver.execute_async_script(changes + """
          const done = arguments[0];
          requestAnimationFrame(() => requestAnimationFrame(() => done()));
        """)

    def test_virtual_grid_skips_placeholders_and_releases_old_wrappers(self):
        driver = self.open_grid("""
          <div data-test="fop-wrapper:first" id="outer">
            <a href="https://www.ocado.com/products/17959011"><img></a>
            <button data-test="counter-button" aria-label="Add item">Add</button>
          </div>
          <div class="product-card-container" id="shell"><div class="image-container"></div></div>
        """)
        self.assertEqual(driver.find_element(By.TAG_NAME, "button").text, "Not vegan")
        with self.subTest("empty shell"):
            self.assertEqual(driver.find_element(By.ID, "shell").get_attribute("class"), "product-card-container")
        self.update_grid(driver, """
          const outer = document.querySelector('#outer');
          const inner = document.createElement('article');
          inner.className = 'product-card-container';
          inner.append(...outer.childNodes);
          inner.querySelector('a').href = 'https://www.ocado.com/products/511102011';
          outer.append(inner);
          document.querySelector('#shell').innerHTML = '<img alt="Loading"><button data-testid="counter-button" aria-label="Add item">Add</button>';
        """)
        self.assertEqual(driver.find_element(By.CSS_SELECTOR, "#outer button").text, "Add")
        self.assertEqual(driver.find_element(By.CSS_SELECTOR, "#outer img").value_of_css_property("opacity"), "1")
        self.assertEqual(driver.find_element(By.CSS_SELECTOR, "#shell button").text, "Unknown vegan")
        self.update_grid(driver, """
          document.querySelector('#shell').setAttribute('data-testid', 'fop-wrapper:17959011');
          document.querySelector('#outer article').remove();
        """)
        self.assertEqual(driver.find_element(By.CSS_SELECTOR, "#shell button").text, "Not vegan")

    def test_add_one_more_counter_retains_host_content_and_action(self):
        driver = self.open_grid("""
          <article class="product-card-container">
            <a href="https://www.ocado.com/products/17959011">Item</a>
            <button class="native" data-test="counter-button" aria-label="Add item">Add</button>
          </article>
        """)
        button = driver.find_element(By.TAG_NAME, "button")
        self.assertEqual(button.text, "Not vegan")
        self.update_grid(driver, """
          const button = document.querySelector('button');
          button.innerHTML = '<span>+</span>';
          window.increments = 0;
          button.firstChild.addEventListener('click', () => window.increments++);
          button.setAttribute('aria-label', 'Add one more to trolley');
          button.dispatchEvent(new MouseEvent('mouseenter'));
        """)
        self.assertEqual((button.text, button.get_attribute("class")), ("+", "native"))
        button.find_element(By.TAG_NAME, "span").click()
        self.assertEqual(driver.execute_script("return window.increments"), 1)
        self.update_grid(driver, """
          const button = document.querySelector('button');
          button.textContent = 'Add';
          button.setAttribute('aria-label', 'Add item');
        """)
        self.assertEqual(button.text, "Add anyway")
        ActionChains(driver).move_to_element(driver.find_element(By.TAG_NAME, "a")).perform()
        self.assertEqual(button.text, "Not vegan")

    def test_hydration_reads_replaced_and_removed_entities_in_the_same_grid(self):
        driver = self.open_grid("""
          <script>
            window.product = {retailerProductId: '999880011', attributes: [{icon: 'vegan'}]};
            window.entities = {first: product};
            window.__INITIAL_STATE__ = {data: {products: {productEntities: entities}}};
          </script>
          <article class="product-card-container">
            <a href="https://www.ocado.com/products/999880011">Item</a>
            <button data-test="counter-button" aria-label="Add item">Add</button>
          </article>
        """)
        button = driver.find_element(By.TAG_NAME, "button")
        self.assertEqual(button.text, "Add")
        for change, label in [
            ("entities.first = {...product, attributes: []}", "Unknown vegan"),
            ("entities.first.iconAttributes = [{file:'vegan'}]", "Add"),
            ("delete entities.first", "Unknown vegan"),
            ("entities.newKey = product", "Add"),
            ("window.__INITIAL_STATE__.data.products.productEntities = {}", "Unknown vegan"),
            ("window.__QUERY_INITIAL_STATE__ = {nested:[product]}", "Add"),
            ("window.__QUERY_INITIAL_STATE__.nested.length = 0", "Unknown vegan"),
            ("window.__QUERY_INITIAL_STATE__.nested.push(product)", "Add"),
        ]:
            with self.subTest(change=change):
                self.update_grid(driver, change + "; document.querySelector('article').classList.toggle('changed');")
                self.assertEqual(button.text, label)

    def test_hydration_prefers_products_to_campaigns_and_sees_late_root_changes(self):
        driver = self.open_grid("""
          <script>
            const featured = {retailerProductId: 999880011, attributes: [{label: ' Vegan '}],
              featuredProductCampaign: {retailerProductId: 999880011}};
            const other = {retailerProductId: 999880012, iconAttributes: [{file: 'vegan'}]};
            window.__INITIAL_STATE__ = {data: {products: {productEntities: {featured}}}, shelf: [other]};
            window.__INITIAL_STATE__.shelf.push(window.__INITIAL_STATE__);
          </script>
          <article class="product-card-container">
            <a href="/products/999880011">Featured</a><button data-test="counter-button" aria-label="Add featured">Add</button>
          </article>
          <article class="product-card-container">
            <a href="/products/999880012">Other</a><button data-test="counter-button" aria-label="Add other">Add</button>
          </article>
        """)
        buttons = driver.find_elements(By.TAG_NAME, "button")
        self.assertEqual([b.text for b in buttons], ["Add", "Add"])
        self.update_grid(driver, """
          document.querySelector('article').classList.add('updated');
          Promise.resolve().then(() => { window.__INITIAL_STATE__ = {}; });
        """)
        self.assertEqual([b.text for b in buttons], ["Unknown vegan", "Unknown vegan"])

    def test_svg_product_links_and_dynamic_literal_xlink_badges(self):
        driver = self.open_grid("""
          <article class="product-card-container">
            <svg><a href="/products/17959011"></a></svg>
            <span data-test="fop-title">Vegan item</span>
            <button data-test="counter-button" aria-label="Add first">Add</button>
          </article>
          <article class="product-card-container">
            <svg><use></use></svg>
            <a href="/products/999880012">Other</a>
            <button data-test="counter-button" aria-label="Add second">Add</button>
          </article>
        """)
        buttons = driver.find_elements(By.TAG_NAME, "button")
        self.assertEqual([b.text for b in buttons], ["Not vegan", "Unknown vegan"])
        self.update_grid(driver, "document.querySelector('use').setAttribute('xlink:href', '#vegan');")
        self.assertEqual(buttons[1].text, "Add")
        self.update_grid(driver, "document.querySelector('use').removeAttribute('xlink:href');")
        self.assertEqual(buttons[1].text, "Unknown vegan")

    def test_safety_precedence_survives_hydration_stale_lists_and_card_reuse(self) -> None:
        html = '''<!doctype html><main>
          <article class="product-card-container" id="conflict">
            <a href="https://www.ocado.com/products/563256011">Sample<img></a>
            <button data-test="counter-button" aria-label="Add sample" onclick="window.addClicks++">Add</button>
          </article>
          <article class="product-card-container" id="negative">
            <a href="https://www.ocado.com/products/17959011">Sample<img></a>
            <button data-test="counter-button" aria-label="Add sample">Add</button>
          </article>
          <article class="product-card-container" id="control">
            <a href="https://www.ocado.com/products/999880011">Sample<img></a>
            <button data-test="counter-button" aria-label="Add sample">Add</button>
          </article>
        </main><script>window.addClicks=0;</script>'''
        # Deliberately stale positive membership must not defeat safety evidence.
        source = userscript()
        marker = "const OFFICIAL_VEGAN_PRODUCT_IDS = new Set(\n    `"
        self.assertIn(marker, source)
        source = source.replace(marker, marker + "\n  563256011 17959011", 1)
        driver = headless_browser()
        self.addCleanup(driver.quit)
        driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
        driver.execute_script(source)
        wait = WebDriverWait(driver, 5)
        def label(card):
            return driver.find_element(By.CSS_SELECTOR, f"#{card} button").text
        wait.until(lambda d: label("control") == "Unknown vegan")
        self.assertEqual(label("conflict"), "Unknown vegan")
        self.assertEqual(label("negative"), "Not vegan")
        driver.execute_script('''
          window.__INITIAL_STATE__ = {data:{products: Object.fromEntries(
            ['563256011','17959011','999880011'].map(id=>[id,{retailerProductId:id,attributes:[{icon:'vegan',label:'Vegan'}]}])
          )}};
          document.querySelector('#control a').textContent='Updated product';
        ''')
        wait.until(lambda d: label("control") == "Add")
        self.assertEqual(label("conflict"), "Unknown vegan")
        self.assertEqual(label("negative"), "Not vegan")
        # The native button stays clickable and reusing the card rechecks its ID.
        driver.execute_script("document.querySelector('#conflict button').click(); document.querySelector('#conflict a').href='https://www.ocado.com/products/511102011';")
        wait.until(lambda d: label("conflict") == "Add")
        driver.execute_script("document.querySelector('#conflict a').href='https://www.ocado.com/products/563256011';")
        wait.until(lambda d: label("conflict") == "Unknown vegan")
        driver.execute_script("document.querySelector('#conflict button').click()")
        self.assertEqual(driver.execute_script("return window.addClicks"), 2)

    def test_safety_evidence_precedes_live_vegan_tags(self) -> None:
        cases = [
            ("17959011", "Not vegan"),
            ("527870011", "Not vegan"),
            ("563256011", "Unknown vegan"),
            ("11260011", "Not vegan"),     # Canderel now lists lactose from milk.
            ("512221011", "Unknown vegan"),  # Chianti with conflicting stock information.
        ]
        html = '<!doctype html><main>' + ''.join(
            f'''<article class="product-card-container" id="p{pid}">
              <a href="https://www.ocado.com/products/vegan-sample/{pid}" onclick="window.linkClicks++;return false">Vegan sample<img></a>
              <svg data-test="product-card-lifestyle-vegan"></svg>
              <button data-test="counter-button" aria-label="Add vegan sample" onclick="window.addClicks++">Add</button>
            </article>''' for pid, _ in cases
        ) + '</main><script>window.addClicks=0;window.linkClicks=0;</script>'
        driver = headless_browser()
        self.addCleanup(driver.quit)
        driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
        driver.execute_script(userscript())
        WebDriverWait(driver, 5).until(lambda d: d.execute_script("return document.getElementById('ocado-vegan-filter-style') !== null"))
        for pid, expected in cases:
            with self.subTest(product=pid):
                button = driver.find_element(By.CSS_SELECTOR, f"#p{pid} button")
                self.assertEqual(button.text, expected)
                self.assertTrue(button.is_enabled())
                driver.execute_script("arguments[0].click()", button)
                driver.find_element(By.CSS_SELECTOR, f"#p{pid} a").click()
        self.assertEqual(driver.execute_script("return window.addClicks"), len(cases))
        self.assertEqual(driver.execute_script("return window.linkClicks"), len(cases))

    def test_catalogue_refresh_labels_without_live_tags(self) -> None:
        cases = [
            ("313619011", "Kleenex Ultra Soft Cube Tissues", "Unknown vegan"),
            ("709615011", "Who Gives A Crap Super Soft Gift Bamboo Tissues", "Add"),
            ("247519011", "Nairn's Chocolate Biscuit Breaks", "Add"),
            ("702174011", "Wild Nutrition Multi Strain Biotic", "Not vegan"),
        ]
        html = '<!doctype html><main>' + ''.join(
            f'''<article class="product-card-container" id="p{pid}">
              <a href="https://www.ocado.com/products/{pid}">{name}<img></a>
              <button data-test="counter-button" aria-label="Add {name}" onclick="window.clicks.push('{pid}')">Add</button>
            </article>''' for pid, name, _ in cases
        ) + '</main><script>window.clicks=[];</script>'
        with headless_browser() as driver:
            driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
            driver.execute_script(userscript())
            WebDriverWait(driver, 5).until(
                lambda d: d.find_element(By.CSS_SELECTOR, "#p313619011 button").text == "Unknown vegan"
            )
            for pid, name, expected in cases:
                with self.subTest(product=name):
                    card = driver.find_element(By.ID, "p" + pid)
                    button = card.find_element(By.TAG_NAME, "button")
                    self.assertEqual(button.text, expected)
                    self.assertTrue(button.is_enabled())
                    self.assertEqual(card.find_element(By.TAG_NAME, "a").get_attribute("href"),
                                     f"https://www.ocado.com/products/{pid}")
                    button.click()
            self.assertEqual(driver.execute_script("return window.clicks"), [pid for pid, _, _ in cases])

    def test_cloned_muted_buttons_can_be_reclassified(self) -> None:
        html = """<!doctype html><main><article class="product-card-container">
          <a href="https://www.ocado.com/products/999880011">Sample</a>
          <button class="native-button" data-test="counter-button" aria-label="Add sample">Add</button>
        </article></main>"""
        driver = headless_browser()
        self.addCleanup(driver.quit)
        driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
        driver.execute_script(userscript())
        wait = WebDriverWait(driver, 5)
        wait.until(lambda d: d.execute_script("return document.querySelector('button').textContent") == "Unknown vegan")
        driver.execute_script("""
          const original=document.querySelector('article');
          for (const [id,product] of [['clone-nonvegan','17959011'],['clone-vegan','511102011']]) {
            const clone=original.cloneNode(true);clone.id=id;
            clone.querySelector('a').href='https://www.ocado.com/products/'+product;
            document.querySelector('main').append(clone);
          }
        """)
        wait.until(lambda d: d.execute_script("return !document.querySelector('#clone-vegan').classList.contains('ocado-vegan-filter-muted');"))
        self.assertEqual(driver.find_element(By.CSS_SELECTOR, "#clone-vegan button").text, "Add")
        self.assertEqual(driver.find_element(By.CSS_SELECTOR, "#clone-vegan button").get_attribute("class"), "native-button")
        self.assertEqual(driver.find_element(By.CSS_SELECTOR, "#clone-nonvegan button").text, "Not vegan")

    def test_keyboard_and_changed_counter_attributes(self) -> None:
        html = """<!doctype html><article class="product-card-container">
          <a href="https://www.ocado.com/products/999880011">Sample</a>
          <button class="native-button" data-test="counter-button" aria-label="Add sample">Add</button>
          <a href="#after">After</a>
        </article>"""
        driver = headless_browser()
        self.addCleanup(driver.quit)
        driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
        driver.execute_script("window.clicks=0;document.querySelector('button').addEventListener('click',()=>window.clicks++);")
        driver.execute_script(userscript())
        wait = WebDriverWait(driver, 5)
        button = driver.find_element(By.TAG_NAME, "button")
        wait.until(lambda d: button.text == "Unknown vegan")
        driver.find_element(By.TAG_NAME, "a").send_keys(Keys.TAB)
        wait.until(lambda d: button.text == "Add anyway")
        button.send_keys(Keys.SPACE)
        self.assertEqual(driver.execute_script("return window.clicks;"), 1)
        button.send_keys(Keys.TAB)
        wait.until(lambda d: button.text == "Unknown vegan")
        driver.execute_script("""
          const button=document.querySelector('button');
          button.textContent='+';
          button.setAttribute('aria-label','Increase quantity');
          button.setAttribute('data-test','quantity-increase');
          button.classList.add('host-counter');
        """)
        wait.until(lambda d: d.execute_script("return !document.querySelector('button').classList.contains('ocado-vegan-filter-muted-add');"))
        self.assertEqual(button.text, "+")
        self.assertEqual(button.get_attribute("class"), "native-button host-counter")

    def test_css_preserves_normal_image_styles_and_lazy_sources(self) -> None:
        html = """<!doctype html><article class="product-card-container">
          <a href="https://www.ocado.com/products/999880011"><img style="opacity: 0.75; width: 40px;"></a>
          <button data-test="counter-button" aria-label="Add sample">Add</button>
        </article>"""
        driver = headless_browser()
        self.addCleanup(driver.quit)
        driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
        original_style = driver.find_element(By.TAG_NAME, "img").get_dom_attribute("style")
        driver.execute_script("""
          window.imageWrites=[];
          new MutationObserver(records=>window.imageWrites.push(...records.map(r=>r.attributeName)))
            .observe(document.querySelector('img'),{attributes:true});
        """)
        driver.execute_script(userscript())
        wait = WebDriverWait(driver, 5)
        wait.until(lambda d: d.execute_script("return getComputedStyle(document.querySelector('img')).opacity") == "0.42")
        self.assertEqual(driver.execute_script("return window.imageWrites;"), [])
        self.assertEqual(driver.find_element(By.TAG_NAME, "img").get_dom_attribute("style"), original_style)
        driver.execute_script("""
          const image=document.querySelector('img');
          image.src='data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=';
          image.srcset=image.src+' 1x';image.sizes='40px';
        """)
        wait.until(lambda d: d.execute_script("return document.querySelector('img').complete;"))
        self.assertEqual(driver.execute_script("return getComputedStyle(document.querySelector('img')).opacity;"), "0.42")
        self.assertEqual(driver.execute_script("return window.imageWrites;"), ["src", "srcset", "sizes"])

    def test_host_updates_survive_muting_and_reclassification(self) -> None:
        html = """<!doctype html><article class="product-card-container">
          <a href="https://www.ocado.com/products/999880011"><img style="opacity: 0.75"></a>
          <button class="native-button" data-test="counter-button" aria-label="Add sample">Add</button>
        </article>"""
        driver = headless_browser()
        self.addCleanup(driver.quit)
        driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
        driver.execute_script(userscript())
        wait = WebDriverWait(driver, 5)
        wait.until(lambda d: d.execute_script("return document.querySelector('button').textContent") == "Unknown vegan")
        driver.execute_script("""
          document.querySelector('button').classList.add('host-updated');
          document.querySelector('img').style.setProperty('opacity', '0.8', 'important');
        """)
        wait.until(lambda d: d.execute_script("return getComputedStyle(document.querySelector('img')).opacity") == "0.42")
        driver.execute_script("document.querySelector('a').href='https://www.ocado.com/products/511102011';")
        wait.until(lambda d: d.execute_script("return document.querySelector('button').textContent") == "Add")
        state = driver.execute_script("""return {
          classes:document.querySelector('button').className,
          opacity:document.querySelector('img').style.opacity,
          priority:document.querySelector('img').style.getPropertyPriority('opacity')
        };""")
        self.assertEqual(state, {"classes": "native-button host-updated", "opacity": "0.8", "priority": "important"})

    def test_native_button_classes_survive_while_muted(self) -> None:
        html = """<!doctype html>
          <button data-test="fop-controls-show-alternatives-button" class="secondary-button">Show alternatives</button>
          <article class="product-card-container">
            <a href="https://www.ocado.com/products/999880011">Sample</a>
            <button class="native-button host-layout" data-test="counter-button" aria-label="Add sample">Add</button>
          </article>"""
        driver = headless_browser()
        self.addCleanup(driver.quit)
        driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
        driver.execute_script(userscript())
        wait = WebDriverWait(driver, 5)
        wait.until(lambda d: d.execute_script("return document.querySelector('article button').textContent") == "Unknown vegan")
        classes = driver.execute_script("return [...document.querySelector('article button').classList];")
        self.assertIn("native-button", classes)
        self.assertIn("host-layout", classes)
        driver.execute_script("document.querySelector('article button').classList.add('host-updated');")
        driver.execute_async_script("const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));")
        self.assertTrue(driver.execute_script("return document.querySelector('article button').classList.contains('host-updated');"))

    def test_source(self) -> None:
        userscript_source_test()

    def test_reviewed_kissabel_apples_keep_the_real_add_button(self) -> None:
        html = '''<html><body><article class="product-card-container">
          <a href="https://www.ocado.com/products/kissabel-british-apples/647140011">Kissabel British Apples<img></a>
          <button data-test="counter-button" aria-label="Add Kissabel British Apples"
            onclick="window.appleClicks=(window.appleClicks||0)+1">Add</button>
          </article></body></html>'''
        with headless_browser() as driver:
            driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
            driver.execute_script(userscript())
            driver.execute_async_script("const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));")
            self.assertFalse(driver.execute_script("return document.querySelector('article').classList.contains('ocado-vegan-filter-muted');"))
            button = driver.find_element(By.TAG_NAME, "button")
            self.assertEqual(button.text, "Add")
            button.click()
            self.assertEqual(driver.execute_script("return window.appleClicks"), 1)
            self.assertEqual(driver.find_element(By.TAG_NAME, "a").get_attribute("href"),
                             "https://www.ocado.com/products/kissabel-british-apples/647140011")

    def test_fixture(self) -> None:
        fixture_smoke_test()

    def test_image_rendering(self) -> None:
        image_rendering_smoke_test()

    def test_image_ownership(self) -> None:
        image_ownership_smoke_test()

    def test_incremental_updates(self) -> None:
        incremental_updates_smoke_test()

    def test_reused_counter(self) -> None:
        reused_counter_smoke_test()

    def test_malformed_hydration(self) -> None:
        malformed_hydration_smoke_test()

    @unittest.skipUnless(os.environ.get("OCADO_LIVE_TESTS") == "1", "Live Ocado checks are opt-in")
    def test_live_pages(self) -> None:
        additional_vegan_search_smoke_test()
        promotions_page_smoke_test()


if __name__ == "__main__":
    unittest.main()
