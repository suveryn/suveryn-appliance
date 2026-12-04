"""One focus ring on the sign-in's password box (suveryn-tracker#306), as a browser draws it.

Needs Playwright with its Chromium (uv run --with pytest --with playwright ...; playwright install chromium) and
skips without. The page is the markup Keycloak's login theme gives a password field with its show-password button,
styled by this theme's stylesheet alone: the rules under test are all the theme's own.
"""

from pathlib import Path

import pytest

CSS = Path(__file__).resolve().parents[1] / "src" / "suveryn" / "login" / "resources" / "css" / "suveryn.css"
PAGE = """<!doctype html><meta charset="utf-8"><style>{css}</style>
<div class="suv-card"><div class="pf-v5-c-input-group">
  <div class="pf-v5-c-input-group__item pf-m-fill"><span class="pf-v5-c-form-control"><input id="password" type="password"></span></div>
  <div class="pf-v5-c-input-group__item"><button class="pf-v5-c-button pf-m-control" type="button" aria-label="Show password">o</button></div>
</div></div>"""
LOOK = """() => { const s = (q) => getComputedStyle(document.querySelector(q));
  return { box: s('.pf-v5-c-input-group').boxShadow, button: s('.pf-m-control').outlineStyle }; }"""


@pytest.fixture(scope="module")
def page():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except sync_api.Error as e:  # no Chromium on this machine
            pytest.skip(f"Playwright's Chromium isn't installed: {e}")
        page = browser.new_page()
        page.set_content(PAGE.format(css=CSS.read_text(encoding="utf-8")))
        yield page
        browser.close()


def test_the_box_rings_for_the_field_and_the_button_rings_alone(page):
    assert page.evaluate(LOOK) == {"box": "none", "button": "none"}
    page.keyboard.press("Tab")  # the password field
    assert page.evaluate("document.activeElement.id") == "password"
    look = page.evaluate(LOOK)
    assert look["box"] != "none" and look["button"] == "none"
    page.keyboard.press("Tab")  # the show-password button
    assert page.evaluate("document.activeElement.className").endswith("pf-m-control")
    look = page.evaluate(LOOK)
    assert look["box"] == "none" and look["button"] != "none"
