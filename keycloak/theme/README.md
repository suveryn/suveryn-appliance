# Sūveryn Keycloak theme

The branded sign-in for sūveryn appliances: Keycloak's **login** pages, **account console** and **emails**, in the sūveryn light theme. Spec: suveryn-brand's [guidelines](https://github.com/suveryn/suveryn-brand/blob/main/guidelines/brand-guidelines.md) and the reviewed login mockup ([*Design rules it keeps*](#design-rules-it-keeps)). The **admin console** is deliberately left as Keycloak ships it: only IT admins see it, and theming it risks breaking on every Keycloak upgrade.

It is a standard Keycloak theme (FreeMarker templates, CSS, message bundles) that **extends Keycloak's own themes** instead of changing Keycloak:

| Part | Extends (Keycloak 26.8) | What differs |
|---|---|---|
| `login` | `keycloak.v2` | `template.ftl`: the page frame (logo, tagline, optional "Air-gapped" badge, centred card), copied from keycloak.v2's with only the frame replaced. `login.ftl`: one line under the password field. `login-reset-password.ftl`: the instruction above the field instead of under the buttons. The chosen account is a line (*Inloggen als …*, *Ander account*) instead of a read-only field, on every page that shows it (the `username` macro in `template.ftl`). `login-otp.ftl` and `login-config-totp.ftl`: the two-step code in boxes (`code-field.ftl`, `resources/js/codeBoxes.js`; [below](#the-two-step-code)), and each label tied to its field. `buttons.ftl`: keycloak.v2's button macros, with one change: a group of two or more buttons is one right-aligned row, the way out first and the main action last, as the chat UI's dialogs (a column on a phone; focus on the way out when deleting; suveryn-tracker#99). Styles, Lucide eye icons for show/hide password and the Lucide languages icon before the language menu (as in the chat UI), messages. Every other page (password update, errors, …) is Keycloak's, inside the sūveryn frame |
| `account` | `keycloak.v3` | Through its supported settings only: logo, favicon, title, stylesheet, messages. The stylesheet gives it the sign-in's fields (hairline border, 6px corners, teal focus ring, no PatternFly underline), sizes (fields and buttons 44px, the masthead's user menu 32px), the brand's text styles, the chat UI's menus and dialogs, and the brand's colours (tokens v3.9): orange for buttons that act and links, ink for the current menu item (an ink bar and bold text), required marks, field errors and notices, and hairline dividers in the sidebar |
| `email` | `keycloak` | `html/template.ftl`: the HTML frame, headed by the lockup (the brand icon, inlined as SVG, next to the wordmark as text; clients that strip SVG, such as Gmail and Outlook for Windows, show the wordmark alone). Messages. Plain-text emails are Keycloak's |

Because only the frame and a few pages are overridden, a Keycloak upgrade keeps working. After an upgrade, compare `src/suveryn/login/template.ftl`, `login.ftl`, `login-reset-password.ftl`, `login-otp.ftl` and `login-config-totp.ftl` with the new `keycloak.v2` versions (the header comment in each says which version they come from). Compare PatternFly's rules in `tests/test_focus.py` too: they are copied from the account console's stylesheet.

## Build

```bash
uv run keycloak/theme/build_theme.py
```

This writes `keycloak/theme/build/theme/suveryn/` (a theme folder) and `keycloak/theme/build/suveryn-keycloak-theme.jar` (the same, for Keycloak's `providers/` folder). It:

1. fetches the brand assets from [suveryn-brand](https://github.com/suveryn/suveryn-brand) at the commit pinned in [`brand-lock.json`](brand-lock.json), and checks each file's SHA-256. The sūveryn mark is all rights reserved, so it is fetched at build time and never committed to this Apache-2.0 repository. To build without internet access, point `SUVERYN_BRAND_REPO` at a local mirror. To move to a newer brand commit: `--update <commit-or-tag>`.
2. crops the logotype's canvas (`logo/suveryn-logotype-light-bg.svg` has blank space to the right of the wordmark). The new viewBox is computed from the shapes and from IBM Plex Mono's own glyph metrics, and the shapes and text are untouched. The wordmark is converted to outlines (paths) from IBM Plex Mono 500, for both the login page (inlined) and the account console (an `<img>`), so neither needs a web font. As live text it flashed in a fallback font on every page load, such as each language switch (suveryn-tracker#13).
3. bundles the fonts (Inter, Space Grotesk; SIL OFL) with their licence texts, plus IBM Plex Mono's licence, since the wordmark's outlines come from it, and the Lucide licence in `THIRD-PARTY-NOTICES.txt`.

## Install

Copy `build/theme/suveryn` into Keycloak's `themes/` folder, or `build/suveryn-keycloak-theme.jar` into `providers/` and run `kc.sh build`. Then select it for the realm (*Realm settings → Themes*, or):

```bash
kcadm.sh update realms/suveryn -s loginTheme=suveryn -s accountTheme=suveryn -s emailTheme=suveryn
```

After a new theme, empty Keycloak's gzip cache (`data/tmp/kc-gzip-cache`) before it starts: Keycloak keeps compressed copies of the theme's files under a version of its own that doesn't change with the theme, and browsers would get the old ones. On the appliance `keycloak.service` does this at every start.

## Design rules it keeps

From the reviewed login mockup and the Sūveryn Design System:

- **Light theme only.** `darkMode=false`, so Keycloak's automatic dark mode is off.
- **Colours** are suveryn-brand's tokens v3.9 (the values below in the sRGB hex the tokens give beside each; the stylesheets carry them in OKLCH, below): background `#FFFFFF`, card `#F8F8FA` (surface), notices `#EEF0F3` (surface-alt), borders the ink at 0.12, text `#010205`, secondary text the ink at 0.62, helper text at 0.55, accent `#FA5B35` (button fills), accent-ink `#BE2E00` (links), teal-ink `#007973` (the badge, a success's check), focus `#08A199`. A link under the pointer turns ink.
- **What each colour means** (the brand guidelines' section of that name, as suveryn-core's chat UI applies it): **orange is for acting only**, the sign-in button, a destructive button in the account console and links; **teal is a system status only**, the "Air-gapped" badge, the focus ring and a success's check; **everything else is ink**: the account console's current menu item (an ink bar and bold text; navigation is never orange), required marks, field errors, warnings and errors, and the label *Current session* (on `surface-alt`).
- **A person's choice has its own marks** (the brand guidelines, suveryn-tracker#286): a check on its own is a system status (a success's check); a checkbox is a ticked box; the chosen option of a choice of one is an ink dot. Keycloak's account console draws a check beside the chosen option of a select's menu (`pf-v5-c-menu__item-select-icon`); the stylesheet hides it and draws the dot, as the chat UI's `Chosen` (#290). The login pages need nothing: their language menu is a native select.
- **Contrast is measured the Design System's way, from OKLCH lightness** ([`tests/oklch_contrast.py`](tests/oklch_contrast.py)): luminance is taken as L³ and the WCAG ratio applied. All text meets 4.5:1 and UI boundaries 3:1, and `test_text_contrast_by_oklch` checks every pair. The mockup's link colour (the accent), helper text (0.40) and badge teal (`#0F8A82`) failed that test; suveryn-brand's tokens were corrected for it ([suveryn-brand#2](https://github.com/suveryn/suveryn-brand/pull/2)), and the theme uses the corrected values.
- **Colours are written in OKLCH** (suveryn-brand tokens v3.9; [`brand-lock.json`](brand-lock.json) pins that commit): the login and account stylesheets carry the brand's tokens as `oklch()` values, and every wash, glow and dimmed line is the token's own hue with an alpha, `oklch(from var(--suv-…) l c h / alpha)`, never a hex or rgba of its own (`test_every_colour_is_a_brand_token_or_one_with_an_alpha`). The contrast tests read both forms. The one exception is the email template, which keeps the tokens' sRGB hex: email clients don't draw `oklch()`.
- **Focus:** one look on every control of both pages, as in the chat UI: a 1px line in the brand's `focus` token (a UI boundary that meets 3:1) with a 3px glow of the teal at 0.15; inside the control for a menu item, the side menu and the show-password button. On an orange button, a 2px gap in white comes first, so the teal never touches the orange. The browser's outline is there but transparent: Windows high contrast draws no shadows and gives every outline a colour.
- **Fonts:** Space Grotesk 600 for the card heading, Inter 400/600 for everything else, and IBM Plex Mono 500 only for the wordmark, drawn as outlines so it is never shown in a fallback font. The fonts are bundled with the theme rather than loaded from Google Fonts: the login page must work air-gapped, and it must not tell a third party when someone signs in.
- **Layout:** centred card, max 560px wide (as the web setup's card), 14px corners; inputs and buttons have 6px corners. In the account console a menu has 10px corners and the brand's `shadow-overlay`, a dialog 14px and `shadow-dialog`. A dialog's buttons stay as Keycloak orders them, the main action first, on the left: turned round by CSS, the Tab key would go through them backwards. The logo is 48px high.
- **Sizes:** fields and buttons 44px high, the language menu 32px: the same heights as the web setup and the chat UI (suveryn-core `packages/chat-ui/src/ui/ui.css`, "sizes"), so the sign-in and the setup line up.
- **Text sizes** are the brand's type scale (suveryn-brand tokens v3.2, `type.groups`): body 15, control 14.5 (buttons), body-sm 13.5 (field labels), ui-sm 13 (the language menu), label 11 (the badge), title 22 (the page's heading); in the account console also subtitle 18 and h3 15 (its sections) and caption 12 (its label). The theme's CSS carries the pixel values, since Keycloak's stylesheet has no generated tokens file; `tests/test_theme.py` checks every `font-size` is one of the scale's.
- **Tagline, verbatim, in every language:** "AI for work that can't leave the premises."
- **Notices** (wrong password, "you need to change your password", expired page, and the account console's toasts) are the brand's one notice box instead of PatternFly's amber, red, blue and green: `surface-alt`, a hairline border, 8px corners (`radius-notice`), ink text. The icon carries the meaning: an ink triangle or circle for warnings and errors, a teal-ink check for a success, a quiet icon for information. Icons are Lucide. Field errors are ink too, with a heavier border (1.5px): the brand has no red and orange means "act", so an error is told apart by its icon and message.
- Under the password field: "Works with your office's existing directory account too." LDAP/AD users sign in with this same form; there is no separate "sign in with" button.

## The two-step code

A box per digit, in two halves with a dash between, at sign-in and when setting up the authenticator app (boards A05, A06 and A09, whose rules it keeps; suveryn-tracker#424).

- **It is one text field.** Its name and what Keycloak receives are as in keycloak.v2. `codeBoxes.js` draws the boxes over it and hides its own text and cursor; without JavaScript it is an ordinary field.
- **The number of boxes** is the realm's (`policy.digits`): six from the first installation, or eight, Keycloak's only other choice. With eight, six digits can still be sent: an app set up earlier keeps giving six. The other way round doesn't work: that app has to be set up again.
- **A digit erased in the middle** leaves its box empty and the others where they are. The field then holds a space there, which goes before the form is sent. A code sent with an empty box is a wrong code, as a short one always was.
- **Nothing is sent by itself** after the last digit: a mistyped one would count as a failed sign-in.

The idea, a field under drawn boxes, is that of [input-otp](https://github.com/guilhermerodz/input-otp) (MIT), which is made for React.

## The "Air-gapped" badge

The badge is the website hero's badge from [suveryn-website](https://github.com/suveryn/suveryn-website) `index.html`: the Lucide wifi-off icon (9×9, stroke-width 2.4), 11px/600 text (the brand's label style), the teal wash and border, 20px radius and `3px 8px` padding, with text and icon in the brand's teal-ink (`#007973`; the website's `#0F8A82` measures 4.1:1 on the badge's wash).

It states a fact, so it shows **only when the installation's network mode is `air-gapped`** ([`network-mode`](../../network-mode/README.md)). Keycloak's unit loads `/etc/suveryn/network-mode.env`, and `theme.properties` reads the mode from that environment (`suverynNetworkMode=${env.SUVERYN_NETWORK_MODE:unknown}`, checked against Keycloak 26.8). When the file is missing or the value is anything else the property is `unknown` and the badge stays off. After changing the mode, restart Keycloak.

## Languages

`en`, `nl` and `fr`, switched with Keycloak's own language menu. The menu shows each language in its own name (English, Nederlands, Français), has a fixed width and sits in the card's top-right corner whatever the title, so it never moves when the language changes (suveryn-tracker#13).

- **English** is UK English. Keycloak's own English strings that use US spelling ("Organization", "Canceling", "Unauthorized") are overridden.
- **Dutch** is formal (*u/uw*). Keycloak's own Dutch strings are mostly formal and used as they are. The login theme adds the sūveryn strings and corrects three spelling errors. The account theme rewrites Keycloak's five informal account-console strings (*je*) and adds the two that Keycloak 26.8 hasn't translated, which would otherwise show in English (suveryn-tracker#9). A test fails if an informal form (*je/jouw/jij*) slips in.
- **French** has only the sūveryn strings; the rest is Keycloak's, which is complete and formal (*vous*).
- Every theme (login, account, email) ships `messages_en`, `messages_nl` and `messages_fr`, which a test checks.
- The tagline and the "Air-gapped" label stay in English in every language, as on the Dutch website.

## Screenshots: the theme against its boards

[`screenshots/shoot.py`](screenshots/README.md) starts Keycloak with the built theme and a throwaway realm and photographs the eight pages a notary can meet, and the code page after a wrong code, at 1440 and 390 px. They are the "code" side of the design boards for the sign-in (the canvas *Sūveryn · interface*, page *Aanmelden*, A01 to A09): a change to the theme is checked against its board there before it is merged, as suveryn-core's screen previews are for the chat UI.

## Tests

```bash
uv run --no-project --with pytest --with fonttools==4.66.1 --with defusedxml==0.7.1 pytest keycloak/theme/tests
```

The tests check the rules above in the sources: parent themes, light only, no admin theme, the tagline, the badge (off by default, website styling), no white on the accent, contrast of every text colour by OKLCH lightness, what each colour means (orange for acting, ink errors, notices and navigation), a choice of one as the ink dot, the account console's text styles, menus, dialogs and label, the focus token, nothing loaded from the internet, IBM Plex Mono only for the wordmark, formal Dutch, UK English, and the built output (crop, outlined logo, fonts, notices). `test_focus.py` reads in a browser that a password box shows one focus ring: the whole box for its field, the eye button alone for itself (suveryn-tracker#306), that every control of both pages has the one focus look (#435), and how the two-step code's boxes take typing, pasting, clicks and the arrow keys (#424). It needs Playwright with its Chromium (add `--with playwright` to the command, after `playwright install chromium` once) and skips without; CI runs it in a job of its own (`theme-focus`), where a missing browser fails. `test_build.py` checks that the jar is byte-for-byte reproducible (fixed entry order, dates and permissions) and that `SUVERYN_BRAND_REPO` can't pass options to git; it needs fontTools, like the build.

Checked by hand against Keycloak 26.8.0 with the `suveryn` development realm from suveryn-core:

- **Login page** in English, Dutch and French, at 1200px and 375px.
- **Wrong password**, the **TOTP set-up page**, the password show/hide toggle, and the badge both on and off.
- **Account console.**
- **Emails** (test email, and "update your account" in English and Dutch) through a local mail catcher.
- Neither the login page nor the account console requested anything from another host.
