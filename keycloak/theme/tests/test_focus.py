"""What the sign-in's fields do in a browser: one focus ring on the password box (suveryn-tracker#306), and the
two-step code in its boxes (suveryn-tracker#424). And the one focus look of every control, on the account console too.

Needs Playwright with its Chromium (uv run --with pytest --with playwright ...; playwright install chromium) and
skips without; CI's theme-focus job sets SUVERYN_REQUIRE_BROWSER, so it fails there rather than skip. The
pages are the markup Keycloak's login theme gives a password field with its show-password button, and code-field.ftl's,
styled by this theme's stylesheet alone: the rules under test are all the theme's own. PatternFly draws a field's
and a control button's border on a pseudo-element; one line here stands in for that, so the border's colour is read too.
"""

import os
from pathlib import Path

import pytest

RESOURCES = Path(__file__).resolve().parents[1] / "src" / "suveryn" / "login" / "resources"
CSS = RESOURCES / "css" / "suveryn.css"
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
           button: s('.pf-m-control').boxShadow !== 'none' }; }"""
RESTING = {"box": False, "field": False, "edge": False, "button": False}


def switch(variable: str) -> bool:
    """A switch from the environment: on or off, in any case; not set or empty: off. Any other word is an error
    (the handbook's one convention for switches)."""
    word = os.environ.get(variable, "").strip().lower()
    if word not in ("", "on", "off"):
        raise ValueError(f"{variable} is a switch: 'on' or 'off'")
    return word == "on"


@pytest.fixture(scope="module")
def browser():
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
        yield browser
        browser.close()


@pytest.fixture
def page(browser):
    page = browser.new_page()
    page.set_content(PAGE.format(stand_in=STAND_IN, css=CSS.read_text(encoding="utf-8")))
    yield page
    page.close()


def test_the_box_rings_for_the_field_and_the_button_rings_alone(page):
    assert page.evaluate(LOOK) == RESTING
    page.keyboard.press("Tab")  # the password field: the whole box, glow and both borders
    assert page.evaluate("document.activeElement.id") == "password"
    assert page.evaluate(LOOK) == {"box": True, "field": True, "edge": True, "button": False}
    page.keyboard.press("Tab")  # the show-password button: its own ring, the box as without focus
    assert page.evaluate("document.activeElement.className").endswith("pf-m-control")
    assert page.evaluate(LOOK) == {**RESTING, "button": True}


# ---- one focus look (suveryn-tracker#435): the teal line and its glow; the browser's own line only as a transparent
# outline, which Windows high contrast draws
ACCOUNT_CSS = RESOURCES.parents[1] / "account" / "resources" / "css" / "account.css"
# PatternFly's own rules that fought the theme's, as Keycloak 26.8.2 ships them (keycloak-account-ui, assets/main-*.css; MIT):
# without them these tests passed while a clicked menu item was dark grey, a link orange and Save's ring cut off
PATTERNFLY = """
button, select, input { background-color: transparent; }
.pf-v5-c-form-control::before, .pf-v5-c-menu-toggle::before { content: ""; border: 1px solid; }
.pf-v5-c-page__sidebar { --pf-v5-global--Color--100: #fff; }
.pf-v5-c-nav { --pf-v5-c-nav__link--focus--Color: #fff; --pf-v5-c-nav__link--focus--BackgroundColor: #3c3f42; }
.pf-v5-c-nav__link:focus { color: var(--pf-v5-c-nav__link--focus--Color); background-color: var(--pf-v5-c-nav__link--focus--BackgroundColor); }
.pf-v5-c-form__group.pf-m-action { overflow: hidden; }
.pf-v5-c-button { --pf-v5-c-button--m-secondary--focus--after--BorderColor: var(--pf-v5-global--primary-color--100); }
.pf-v5-c-button.pf-m-secondary { --pf-v5-c-button--after--BorderColor: var(--pf-v5-c-button--m-secondary--after--BorderColor); }
.pf-v5-c-button.pf-m-secondary:focus { --pf-v5-c-button--after--BorderColor: var(--pf-v5-c-button--m-secondary--focus--after--BorderColor); }
.pf-v5-c-button::after { content: ""; border: 1px solid; border-color: var(--pf-v5-c-button--after--BorderColor); }"""
FOCUSED = """() => { const e = document.activeElement, of = (n, p) => getComputedStyle(n, p);
  const as = (c) => { const i = Object.assign(document.createElement('i'), { style: `color: ${c}` }); document.body.append(i);
                      const v = of(i).color; i.remove(); return v; };
  const teal = as('oklch(0.6400 0.1100 188.40)'), accent = as('oklch(0.6770 0.2010 34.60)'), o = of(e), r = e.getBoundingClientRect();
  const drawn = [of(e), of(e, '::before'), of(e, '::after'), of(e.parentElement, '::before')].map((c) => c.boxShadow + ' ' + c.borderTopColor);
  let whole = true;  // nothing round it cuts the ring off, which reaches 6px at most
  for (let p = o.boxShadow === 'none' || o.boxShadow.includes('inset') ? null : e.parentElement; p; p = p.parentElement) {
    const b = p.getBoundingClientRect();
    if (of(p).overflowY !== 'visible' && (b.top > r.top - 6 || b.bottom < r.bottom + 6)) whole = false; }
  return { teal: drawn.some((d) => d.includes(teal)), orange: drawn.some((d) => d.includes(accent)), whole,
           grey: /^rgb/.test(o.backgroundColor) && o.backgroundColor !== 'rgba(0, 0, 0, 0)', outline: o.outlineStyle + ' ' + o.outlineColor }; }"""
LOOK_ON_FOCUS = {"teal": True, "orange": False, "whole": True, "grey": False, "outline": "solid rgba(0, 0, 0, 0)"}
LOGIN_PAGE = """<div class="suv-body"><div class="suv-card">
<div class="pf-v5-c-login__main-header-utilities"><span class="pf-v5-c-form-control"><select><option>English</option></select></span></div>
<a href="#x">Forgot password?</a><span class="pf-v5-c-input-group__item"><button class="pf-v5-c-button pf-m-control">o</button></span>
<button class="pf-v5-c-button pf-m-link">Resend</button><a class="pf-v5-c-button pf-m-secondary" href="#x">Back to sign in</a>
<input type="checkbox"><button class="pf-v5-c-button pf-m-primary">Sign in</button></div></div>"""
ACCOUNT_PAGE = """<div class="pf-v5-c-masthead"><button class="pf-v5-c-menu-toggle">Anna</button><button class="pf-v5-c-menu-toggle pf-m-plain">:</button></div>
<div class="pf-v5-c-page__sidebar"><nav class="pf-v5-c-nav"><a class="pf-v5-c-nav__link" href="#x">Applications</a></nav></div>
<a href="#x">A link</a><button class="pf-v5-c-menu__item">Sign out</button><span class="pf-v5-c-form-control"><input></span>
<button class="pf-v5-c-button pf-m-link">Refresh</button><button class="pf-v5-c-button pf-m-secondary">Update</button>
<div class="pf-v5-c-form__group pf-m-action"><button class="pf-v5-c-button pf-m-primary">Save</button>
<button class="pf-v5-c-button pf-m-danger">Delete</button></div>"""


@pytest.mark.parametrize("css, markup, controls", [(CSS, LOGIN_PAGE, 7), (ACCOUNT_CSS, ACCOUNT_PAGE, 10)], ids=["login", "account"])
def test_every_control_has_the_one_focus_look(browser, css, markup, controls):
    page = browser.new_page()
    page.set_content(f"<!doctype html><meta charset=utf-8><style>{PATTERNFLY}{css.read_text(encoding='utf-8')}</style>{markup}")
    for _ in range(controls):
        page.keyboard.press("Tab")
        name = page.evaluate("document.activeElement.outerHTML.slice(0, 80)")
        assert page.evaluate(FOCUSED) == LOOK_ON_FOCUS, name
    page.close()


# ---- the two-step code (code-field.ftl's markup; PatternFly's border-box, 15px and zero input border stand in)
CODE = """<!doctype html><meta charset="utf-8"><style>
* {{ box-sizing: border-box; }} body {{ margin: 0; }} input {{ border: 0; font: inherit; }} {css}</style>
<div class="suv-card" style="padding: 20px"><form action="javascript:void 0"><label for="otp">One-time code</label>
<span class="pf-v5-c-form-control{error}" data-code-digits="{digits}"><input id="otp" name="otp" type="text" inputmode="numeric" autocomplete="one-time-code" aria-describedby="otp-hint"></span><script>{js}</script>
<span id="otp-hint">The six digits</span><button>Sign in</button></form><input id="other"></div>"""
BOXES = """() => [...document.querySelectorAll('.suv-code-boxes > span')].map((b) => b.textContent || '_').join('')"""
ACTIVE = """() => [...document.querySelectorAll('.suv-code-boxes > span')].findIndex((b) => b.classList.contains('suv-active'))"""


class Code:
    """A page with the code's field, and what a person sees of it: "12__56" and the box with the focus border."""

    def __init__(self, browser, digits=6, error="", **context):
        self.context = browser.new_context(**context)
        self.page = self.context.new_page()
        js = (RESOURCES / "js" / "codeBoxes.js").read_text(encoding="utf-8")
        self.page.set_content(CODE.format(css=CSS.read_text(encoding="utf-8"), js=js, digits=digits, error=error))
        self.page.evaluate("""() => { window.sent = []; document.querySelector('form').addEventListener('submit', (e) => {
            e.preventDefault(); sent.push(new FormData(e.target).get('otp')); }); }""")

    @property
    def sees(self):
        return self.page.evaluate(BOXES), self.page.evaluate(ACTIVE)

    def keys(self, *keys):
        for key in keys:
            self.page.keyboard.press(key)
        return self.sees

    def type(self, text):
        self.page.keyboard.type(text)
        return self.sees

    def click(self, box, at=0.5):
        b = self.page.locator(".suv-code-boxes > span").nth(box).bounding_box()
        self.page.mouse.click(b["x"] + b["width"] * at, b["y"] + b["height"] / 2)
        return self.sees

    def paste(self, text):
        self.page.evaluate("(t) => document.execCommand('insertText', false, t)", text)
        return self.sees

    def sent(self):
        return self.page.evaluate("sent")


@pytest.fixture
def code(browser):
    made = []

    def make(**options):
        made.append(Code(browser, **options))
        made[-1].page.focus("#otp")
        return made[-1]
    yield make
    for c in made:
        c.context.close()


def test_a_typed_digit_goes_to_the_next_box_and_nothing_is_sent_by_itself(code):
    c = code()
    assert c.sees == ("______", 0)
    assert c.type("48a1 3") == ("4813__", 4)   # digits only
    assert c.type("92") == ("481392", 5)       # full: the last box keeps the border
    assert c.type("7") == ("481392", 5)
    assert c.sent() == []
    c.keys("Enter")
    assert c.sent() == ["481392"]


def test_backspace_at_the_end_goes_back_box_by_box(code):
    c = code()
    c.type("481392")
    assert c.keys("Backspace") == ("48139_", 5)
    assert c.keys("Backspace") == ("4813__", 4)


@pytest.mark.parametrize("text", ["Code: 123 456", "123456", "123-456", " 123456\n", "12345678"])
def test_a_pasted_code_fills_the_boxes_whatever_stands_around_it(code, text):
    c = code()
    assert c.paste(text) == ("123456", 5)
    c.click(2)
    assert c.paste("654 321")[0] == "654321"  # a whole code replaces what was there, wherever the cursor is


@pytest.mark.parametrize("at", [0.1, 0.9])
def test_a_click_selects_a_digit_and_only_that_digit_changes(code, at):
    c = code()
    c.type("123456")
    assert c.click(2, at) == ("123456", 2)
    assert c.type("9") == ("129456", 3)        # typing replaces it
    assert c.click(2, at) == ("129456", 2)
    assert c.keys("Backspace") == ("12_456", 2)  # erased: the others stay in their boxes
    assert c.type("3") == ("123456", 3)
    c.click(4, at)
    assert c.keys("Delete") == ("1234_6", 4)
    assert c.type("x") == ("1234_6", 4)        # a letter does nothing
    assert c.type("5") == ("123456", 5)
    c.click(1, at)
    assert c.type("x") == ("123456", 1)        # nor on a selected digit
    c.keys("Enter")
    assert c.sent() == ["123456"]


def test_an_erased_digit_leaves_no_space_in_what_is_sent(code):
    c = code()
    c.type("123456")
    c.click(2)
    c.keys("Backspace", "Enter")
    assert c.sent() == ["12456"]


def test_the_arrow_keys_go_from_box_to_box(code):
    c = code()
    c.type("123456")
    assert c.keys("ArrowLeft", "ArrowLeft") == ("123456", 3)
    assert c.keys("Backspace") == ("123_56", 3)  # the marked box, not the one before it
    assert c.keys("Backspace") == ("12__56", 2)  # already empty: on to the one before
    assert c.type("34") == ("123456", 4)
    assert c.keys("Home") == ("123456", 0)
    assert c.type("9") == ("923456", 1)
    assert c.keys("End") == ("923456", 5)
    assert c.keys("ArrowRight") == ("923456", 5)
    assert c.keys("Control+a", "Backspace") == ("______", 0)
    c.type("123456")
    c.keys("Control+ArrowLeft")  # the browser's own way to move ends on a digit too, said by an event of its own
    c.page.wait_for_function(f"({ACTIVE})() === 0")
    assert c.keys("Backspace") == ("_23456", 0)


def test_a_click_past_the_last_digit_goes_to_the_next_empty_box(code):
    c = code()
    c.type("12")
    assert c.click(5) == ("12____", 2)
    assert c.click(0) == ("12____", 0)
    c.page.click("label")
    assert c.sees[0] == "12____"


def test_coming_back_with_the_tab_key_goes_to_the_first_empty_box_and_leaving_takes_the_border_away(code):
    c = code()
    c.type("123456")
    c.click(1)
    c.keys("Backspace", "Tab")
    assert c.sees == ("1_3456", -1)
    assert c.keys("Shift+Tab") == ("1_3456", 1)


def test_a_filled_in_code_shows_in_the_boxes(code):
    """As a phone or a password manager does it: the value at once, without keys."""
    c = code()
    c.page.fill("#otp", "123456")
    assert c.sees == ("123456", 5)


def test_a_page_the_browser_brings_back_shows_the_code_it_holds(code):
    c = code()
    c.page.evaluate("document.querySelector('#otp').value = '1234'; dispatchEvent(new Event('pageshow'))")
    assert c.sees[0] == "1234__"


def test_with_the_systems_own_colours_the_dash_the_cursor_and_the_active_box_are_seen(code):
    c = code(forced_colors="active")
    look = c.page.evaluate("""() => { const s = (q, p) => getComputedStyle(document.querySelector(q), p);
      return [s('.suv-code-second-half', '::before').backgroundColor, s('.suv-caret', '::after').backgroundColor, s('.suv-active').outlineStyle]; }""")
    assert look == ["rgb(0, 0, 0)", "rgb(0, 0, 0)", "solid"]


def test_eight_digits_are_two_groups_of_four_and_six_can_still_be_sent(code):
    c = code(digits=8)
    assert c.type("123456") == ("123456__", 6)
    c.keys("Enter")
    assert c.sent() == ["123456"]
    assert c.type("78") == ("12345678", 7)
    halves = c.page.evaluate("[...document.querySelectorAll('.suv-code-boxes > span')].map((b) => b.className.includes('second-half'))")
    assert halves == [i == 4 for i in range(8)]


@pytest.mark.parametrize("digits", [6, 8])
@pytest.mark.parametrize("width", [560, 360, 320])
def test_the_boxes_stay_in_one_row_and_nothing_scrolls_sideways(code, digits, width):
    c = code(digits=digits, viewport={"width": width, "height": 600})
    boxes = [b.bounding_box() for b in c.page.locator(".suv-code-boxes > span").all()]
    assert len({b["y"] for b in boxes}) == 1 and {b["height"] for b in boxes} == {44}
    assert len({round(b["width"], 1) for b in boxes}) == 1 and boxes[0]["width"] >= 24
    if width == 560:
        assert boxes[0]["width"] == 44
        assert abs(boxes[0]["x"] + boxes[-1]["x"] + 44 - 560) < 1  # centred
    assert c.page.evaluate("document.documentElement.scrollWidth") == width


def test_a_screen_reader_meets_one_named_field(code):
    c = code()
    c.type("12")
    field = c.page.get_by_role("textbox", name="One-time code")
    assert field.count() == 1 and field.input_value() == "12"
    tree = c.page.locator("form").aria_snapshot()
    assert tree.count("textbox") == 1 and "One-time code" in tree


def test_the_focus_border_is_the_only_mark_and_stays_after_a_wrong_code(code):
    look = """() => { const teal = Object.assign(document.createElement('i'), {style: 'color: var(--suv-teal-focus)'});
      document.body.append(teal); const focus = getComputedStyle(teal).color; teal.remove();
      return [...document.querySelectorAll('.suv-code-boxes > span')].map((b) => getComputedStyle(b).borderTopColor === focus); }"""
    for error in ("", " pf-m-error"):
        c = code(error=error)
        assert c.page.evaluate(look) == [True] + [False] * 5, error
        # the field's own text and cursor are never seen
        assert c.page.evaluate("""() => { const s = getComputedStyle(document.querySelector('#otp'));
            return [s.webkitTextFillColor, s.caretColor, s.backgroundColor]; }""") == ["rgba(0, 0, 0, 0)"] * 3


def test_without_javascript_it_is_one_ordinary_field(browser):
    context = browser.new_context(java_script_enabled=False)
    page = context.new_page()
    page.set_content(CODE.format(css=CSS.read_text(encoding="utf-8"), js=(RESOURCES / "js" / "codeBoxes.js").read_text(encoding="utf-8"), digits=6, error=""))
    page.focus("#otp")
    page.keyboard.type("123456")
    assert page.input_value("#otp") == "123456" and page.locator(".suv-code-boxes").count() == 0
    context.close()
