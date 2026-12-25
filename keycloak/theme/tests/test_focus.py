"""One focus ring on the sign-in's password box (suveryn-tracker#306), as a browser draws it.

Needs Playwright with its Chromium (uv run --with pytest --with playwright ...; playwright install chromium) and
skips without; CI's theme-focus job sets SUVERYN_REQUIRE_BROWSER, so it fails there rather than skip. The page is the markup Keycloak's login theme gives a password field with its show-password button,
styled by this theme's stylesheet alone: the rules under test are all the theme's own. PatternFly draws a field's
and a control button's border on a pseudo-element; one line here stands in for that, so the border's colour is read too.
"""

import os
from pathlib import Path

import pytest

CSS = Path(__file__).resolve().parents[1] / "src" / "suveryn" / "login" / "resources" / "css" / "suveryn.css"
STAND_IN = '.pf-v5-c-form-control::before, .pf-v5-c-button.pf-m-control::after { content: ""; border: 1px solid; }'
PAGE = """<!doctype html><meta charset="utf-8"><style>{stand_in}{css}</style>
<div class="suv-card"><div class="pf-v5-c-input-group">
  <div class="pf-v5-c-input-group__item pf-m-fill"><span class="pf-v5-c-form-control"><input id="password" type="password"></span></div>
  <div class="pf-v5-c-input-group__item"><button class="pf-v5-c-button pf-m-control" type="button" aria-label="Show password">o</button></div>
</div></div>"""
LOOK = """() => { const s = (q, pseudo) => getComputedStyle(document.querySelector(q), pseudo);
  const teal = s('.suv-card').getPropertyValue('--suv-teal-focus').trim();
  const probe = Object.assign(document.createElement('i'), { style: `color: ${teal}` }); document.body.append(probe);
  const focus = getComputedStyle(probe).color; probe.remove();
  return { box: s('.pf-v5-c-input-group').boxShadow !== 'none',
           field: s('.pf-v5-c-form-control', '::before').borderTopColor === focus,
           edge: s('.pf-m-control', '::after').borderTopColor === focus,
           button: s('.pf-m-control').outlineStyle !== 'none' }; }"""
RESTING = {"box": False, "field": False, "edge": False, "button": False}


def switch(variable: str) -> bool:
    """A switch from the environment: on or off, in any case; not set or empty: off. Any other word is an error
    (the handbook's one convention for switches)."""
    word = os.environ.get(variable, "").strip().lower()
    if word not in ("", "on", "off"):
        raise ValueError(f"{variable} is a switch: 'on' or 'off'")
    return word == "on"


@pytest.fixture(scope="module")
def page():
    required = switch("SUVERYN_REQUIRE_BROWSER")
    try:
        from playwright import sync_api
    except ImportError:
        if required:
            raise
        pytest.skip("Playwright isn't installed")
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except sync_api.Error as e:  # no Chromium on this machine
            if required:
                raise
            pytest.skip(f"Playwright's Chromium isn't installed: {e}")
        page = browser.new_page()
        page.set_content(PAGE.format(stand_in=STAND_IN, css=CSS.read_text(encoding="utf-8")))
        yield page
        browser.close()


def test_the_box_rings_for_the_field_and_the_button_rings_alone(page):
    assert page.evaluate(LOOK) == RESTING
    page.keyboard.press("Tab")  # the password field: the whole box, glow and both borders
    assert page.evaluate("document.activeElement.id") == "password"
    assert page.evaluate(LOOK) == {"box": True, "field": True, "edge": True, "button": False}
    page.keyboard.press("Tab")  # the show-password button: its own ring, the box as without focus
    assert page.evaluate("document.activeElement.className").endswith("pf-m-control")
    assert page.evaluate(LOOK) == {**RESTING, "button": True}
