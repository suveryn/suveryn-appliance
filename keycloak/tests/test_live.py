"""A real Keycloak, set up as suveryn-provision sets it up, shows our sign-in and signs the administrator in.

    SUVERYN_TEST_KEYCLOAK_DB_PASSWORD=... python3 -m pytest keycloak/tests        (the README says what it needs)

The Keycloak is the one provision/versions.json pins (distribution.py), with keycloak.conf.example and
quarkus.properties as its configuration, the built theme in providers/, ``kc.sh build``, the production realm
from build_realm.py with an administrator as the web setup hands one over, ``kc.sh import`` and
``kc.sh start --optimized``: the steps of suveryn-provision's keycloak_install and keycloak, in its order.
The test stands where the appliance's reverse proxy stands: it reaches Keycloak on loopback and says, as the
proxy does, that the person came over https to the office's name. Nothing here is a real person or office.

Skipped without Java 21, the built theme, a suveryn-core with the pinned commit, or the database's password;
CI's keycloak job sets SUVERYN_REQUIRE_KEYCLOAK, which turns a skip into a failure (../conftest.py).
"""

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import shutil
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

KEYCLOAK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KEYCLOAK))
import distribution  # noqa: E402

JAR = KEYCLOAK / "theme" / "build" / "suveryn-keycloak-theme.jar"
THEME = KEYCLOAK / "theme" / "src" / "suveryn" / "login"
LOCK = json.loads((KEYCLOAK / "realm" / "realm-lock.json").read_text())
CORE = os.environ.get("SUVERYN_CORE_REPO") or os.environ.get("SUVERYN_CORE") or str(KEYCLOAK.parents[1] / "suveryn-core")
CONF = dict(line.split("=", 1) for line in (KEYCLOAK / "keycloak.conf.example").read_text().splitlines()
            if "=" in line and not line.startswith("#"))
PUBLIC = "https://suveryn.office.example"  # keycloak.conf.example's stand-in for the office's name
ISSUER = f"{CONF['hostname']}/realms/suveryn"
LOCAL = f"http://127.0.0.1:{CONF['http-port']}{CONF['http-relative-path']}"
HEALTH = f"http://127.0.0.1:{CONF['http-management-port']}{CONF['http-relative-path']}/health/ready"
ADMINISTRATOR = {"name": "Anne de Smet", "email": "anne@office.example", "password": "a-made-up-password-for-the-test"}
# What the reverse proxy adds (keycloak.conf.example: proxy-headers=xforwarded).
PROXY = {"X-Forwarded-Proto": "https", "X-Forwarded-Host": urllib.parse.urlsplit(PUBLIC).hostname, "X-Forwarded-For": "192.0.2.10"}


class Browser:
    """A person's browser, as far as signing in needs one: it keeps cookies and never follows a redirect
    by itself, so the test sees where Keycloak sends it. No proxy from the environment: this is loopback."""

    def __init__(self):
        class Stay(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), Stay)
        self.cookies: dict[str, str] = {}

    def request(self, url: str, form: dict | None = None, language: str = "en") -> tuple[int, dict, str]:
        """(status, headers, body) of the public ``url``, asked of the local Keycloak."""
        assert url.startswith(CONF["hostname"]), f"Keycloak sent the person outside its own address: {url}"
        headers = {**PROXY, "Accept-Language": language}
        if self.cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        try:
            response = self.opener.open(urllib.request.Request(LOCAL + url[len(CONF["hostname"]):], data, headers), timeout=30)
        except urllib.error.HTTPError as e:  # 302 (Stay) and the error pages
            response = e
        for cookie in response.headers.get_all("Set-Cookie") or []:
            name, _, value = cookie.split(";", 1)[0].partition("=")
            self.cookies[name.strip()] = value
        return response.status, dict(response.headers), response.read().decode()


def authorization_url(challenge: str = "", state: str = "s") -> str:
    """Where the gateway sends a person to sign in (suveryn-core's client, as the production realm has it)."""
    return f"{ISSUER}/protocol/openid-connect/auth?" + urllib.parse.urlencode({
        "client_id": "suveryn-chat", "redirect_uri": f"{PUBLIC}/auth/callback", "response_type": "code", "scope": "openid",
        "state": state, "code_challenge": challenge or "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM", "code_challenge_method": "S256"})


def messages(language: str) -> dict[str, str]:
    """The theme's own words for the sign-in pages in one language (a Java properties file)."""
    lines = (THEME / "messages" / f"messages_{language}.properties").read_text(encoding="utf-8").splitlines()
    pairs = (line.split("=", 1) for line in lines if "=" in line and not line.lstrip().startswith("#"))
    # MessageFormat writes an apostrophe twice; \uXXXX is the file format's own escape.
    return {k.strip(): v.strip().replace("''", "'").encode("ascii", "backslashreplace").decode("unicode_escape") for k, v in pairs}


def run(*command, env: dict, what: str) -> None:
    done = subprocess.run([str(c) for c in command], env=env, capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, f"{what} failed:\n{(done.stdout + done.stderr)[-3000:]}"


@pytest.fixture(scope="module")
def keycloak(tmp_path_factory):
    """A started Keycloak with the production realm; yields the realm's client secret for the gateway."""
    java = str(Path(os.environ["JAVA_HOME"]) / "bin" / "java") if os.environ.get("JAVA_HOME") else shutil.which("java")
    version = subprocess.run([java, "-version"], capture_output=True, text=True).stderr if java else ""
    if not re.search(r'version "21\.', version):
        pytest.skip("needs Java 21 on PATH, the appliance's (openjdk-21-jre-headless)")
    if not JAR.exists():
        pytest.skip("the theme isn't built: uv run keycloak/theme/build_theme.py")
    if subprocess.run(["git", "-C", CORE, "cat-file", "-e", LOCK["commit"]], capture_output=True).returncode:
        pytest.skip(f"no suveryn-core with commit {LOCK['commit'][:7]} at {CORE}")
    db_password = os.environ.get("SUVERYN_TEST_KEYCLOAK_DB_PASSWORD")
    if not db_password:
        pytest.skip("needs SUVERYN_TEST_KEYCLOAK_DB_PASSWORD: the password of an empty PostgreSQL database for Keycloak")

    work = tmp_path_factory.mktemp("keycloak")
    home = distribution.unpacked(work)
    # suveryn-provision's keycloak_install: the configuration as it is, the theme, then the build.
    shutil.copyfile(KEYCLOAK / "keycloak.conf.example", home / "conf" / "keycloak.conf")
    shutil.copyfile(KEYCLOAK / "quarkus.properties", home / "conf" / "quarkus.properties")
    shutil.copy2(JAR, home / "providers")
    # Keycloak's own variables only: nothing else from this machine reaches it. KC_DB_URL is for a
    # PostgreSQL that isn't where keycloak.conf.example expects the appliance's.
    env = {"PATH": os.environ["PATH"], "HOME": str(work), "KC_DB_PASSWORD": db_password}
    if os.environ.get("JAVA_HOME"):  # as provisioning gives kc.sh its Java
        env["JAVA_HOME"] = os.environ["JAVA_HOME"]
    if os.environ.get("SUVERYN_TEST_KEYCLOAK_DB_URL"):
        env["KC_DB_URL"] = os.environ["SUVERYN_TEST_KEYCLOAK_DB_URL"]
    kc = home / "bin" / "kc.sh"
    run(kc, "build", env=env, what="kc.sh build")
    # suveryn-provision's keycloak: the realm with the web setup's administrator, imported once.
    out = work / "realm"
    (work / "administrator.json").write_text(json.dumps(ADMINISTRATOR))
    run(sys.executable, KEYCLOAK / "realm" / "build_realm.py", "--public-url", PUBLIC, "--out", out,
        "--administrator", work / "administrator.json", env={**env, "SUVERYN_CORE_REPO": CORE}, what="build_realm.py")
    run(kc, "import", "--file", out / "suveryn-realm.json", "--optimized", env=env, what="kc.sh import (Keycloak refused the realm)")
    oidc = dict(line.split("=", 1) for line in (out / "gateway-oidc.env").read_text().splitlines())
    assert oidc["SUVERYN_OIDC_ISSUER"] == ISSUER

    log = (work / "keycloak.log").open("w")
    server = subprocess.Popen([str(kc), "start", "--optimized"], env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(180):
            try:
                if opener.open(HEALTH, timeout=2).status == 200:
                    break
            except OSError:
                pass
            assert server.poll() is None, f"Keycloak stopped:\n{(work / 'keycloak.log').read_text()[-3000:]}"
            time.sleep(1)
        else:
            pytest.fail(f"Keycloak wasn't ready in three minutes:\n{(work / 'keycloak.log').read_text()[-3000:]}")
        # whether core's realm lets the chat client use a person's own manage-account (suveryn-tracker#128)
        maps = json.loads((out / "suveryn-realm.json").read_text()).get("clientScopeMappings", {}).get("account", [])
        yield {**oidc, "maps_manage_account": any(m.get("client") == oidc["SUVERYN_OIDC_CLIENT_ID"] for m in maps)}
    finally:
        server.terminate()
        try:
            server.wait(timeout=30)
        except subprocess.TimeoutExpired:
            server.kill()
        log.close()


@pytest.mark.parametrize("language", ["nl", "fr", "en"])
def test_the_sign_in_page_is_ours_in_each_language(keycloak, language):
    browser = Browser()
    status, _, page = browser.request(authorization_url(), language=language)
    assert status == 200, page[:500]
    assert re.search(rf'<html[^>]*\blang="{language}"', page)
    # Our words, not Keycloak's: the note under the password field exists only in the sūveryn theme.
    assert html.unescape(messages(language)["suverynDirectoryHint"]) in html.unescape(page)
    # Our logo, drawn in the page (login/suveryn-logo.ftl, made by build_theme.py), and our stylesheet as built.
    built = KEYCLOAK / "theme" / "build" / "theme" / "suveryn" / "login"
    assert re.search(r'<path[^>]*\bd="([^"]+)"', (built / "suveryn-logo.ftl").read_text()).group(1) in page
    [stylesheet] = re.findall(r'href="([^"]+/css/suveryn\.css)"', page)
    status, _, css = browser.request(urllib.parse.urljoin(CONF["hostname"], stylesheet))
    assert status == 200 and css == (built / "resources" / "css" / "suveryn.css").read_text(encoding="utf-8")


def sign_in(browser: Browser, password: str, challenge: str = "") -> tuple[int, dict, str]:
    status, _, page = browser.request(authorization_url(challenge))
    assert status == 200, page[:500]
    action = html.unescape(re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', page).group(1))
    return browser.request(action, {"username": ADMINISTRATOR["email"], "password": password})


def test_a_wrong_password_signs_nobody_in(keycloak):
    status, headers, page = sign_in(Browser(), "not-the-password-at-all")
    assert status == 200 and "Location" not in headers  # the sign-in page again, with its message
    assert 'id="kc-form-login"' in page and 'id="input-error-username"' in page


def test_the_offices_administrator_signs_in_end_to_end(keycloak):
    """The whole of it, as the gateway does it: the page, the password, the code, the tokens."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    browser = Browser()
    status, headers, page = sign_in(browser, ADMINISTRATOR["password"], challenge)
    assert status == 302, f"no way back to sūveryn after the password ({status}):\n{page[:800]}"
    back = urllib.parse.urlsplit(headers["Location"])
    assert headers["Location"].startswith(f"{PUBLIC}/auth/callback?")
    answer = dict(urllib.parse.parse_qsl(back.query))
    assert answer["state"] == "s" and answer["iss"] == ISSUER
    status, _, body = Browser().request(f"{ISSUER}/protocol/openid-connect/token", {
        "grant_type": "authorization_code", "code": answer["code"], "redirect_uri": f"{PUBLIC}/auth/callback",
        "client_id": keycloak["SUVERYN_OIDC_CLIENT_ID"], "client_secret": keycloak["SUVERYN_OIDC_CLIENT_SECRET"],
        "code_verifier": verifier})
    assert status == 200, body
    claims = [json.loads(base64.urlsafe_b64decode(t.split(".")[1] + "==")) for t in (json.loads(body)["id_token"], json.loads(body)["access_token"])]
    assert claims[0]["iss"] == ISSUER and claims[0]["email"] == ADMINISTRATOR["email"]
    assert "suveryn-admin" in claims[1]["realm_access"]["roles"]
    # the administrator holds Keycloak's default role, so its own manage-account, as an account added in Users does:
    # with a core whose realm maps it to the chat client, the gateway can keep their language on their account
    # (suveryn-tracker#128; an imported account holds the default role only when the realm file names it)
    account = (claims[1].get("resource_access") or {}).get("account", {}).get("roles", [])
    assert ("manage-account" in account) == keycloak["maps_manage_account"], account


def totp(secret: str) -> str:
    """The six digits an authenticator app shows now for the secret Keycloak's page gives (RFC 6238)."""
    digest = hmac.new(secret.encode(), struct.pack(">Q", int(time.time() // 30)), hashlib.sha1).digest()
    at = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[at:at + 4])[0] & 0x7FFFFFFF) % 10**6:06d}"


def test_two_step_sign_in_is_set_up_and_used_with_the_codes_in_boxes(keycloak):
    """suveryn-tracker#424: our two pages in the real Keycloak. The fields keep the names Keycloak reads, each is
    named by its label, and the code signs the person in. Last here: from now on the administrator needs a code."""
    browser = Browser()
    status, headers, page = browser.request(authorization_url() + "&kc_action=CONFIGURE_TOTP")
    action = html.unescape(re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', page).group(1))
    status, headers, page = browser.request(action, {"username": ADMINISTRATOR["email"], "password": ADMINISTRATOR["password"]})
    if status == 302:
        status, headers, page = browser.request(headers["Location"])
    assert status == 200 and 'data-code-digits="6"' in page and "/js/codeBoxes.js" in page, page[:800]
    ids = set(re.findall(r'<input[^>]*\bid="([^"]+)"', page))
    assert {"totp", "userLabel"} <= set(re.findall(r'<label[^>]*\bfor="([^"]+)"', page)) <= ids | {"login-select-toggle"}
    form = html.unescape(re.search(r'<form action="([^"]+)"[^>]*id="kc-totp-settings-form"', page).group(1))
    secret = html.unescape(re.search(r'name="totpSecret" value="([^"]+)"', page).group(1))
    # a wrong code: the sentence is under the field and describes it
    _, _, page = browser.request(form, {"totp": "000000", "totpSecret": secret, "userLabel": "phone"})
    assert 'aria-describedby="input-error-otp-code"' in page and 'id="input-error-otp-code"' in page
    form = html.unescape(re.search(r'<form action="([^"]+)"[^>]*id="kc-totp-settings-form"', page).group(1))
    secret = html.unescape(re.search(r'name="totpSecret" value="([^"]+)"', page).group(1))
    status, headers, page = browser.request(form, {"totp": totp(secret), "totpSecret": secret, "userLabel": "phone"})
    assert status == 302, page[:800]

    browser = Browser()
    status, headers, page = sign_in(browser, ADMINISTRATOR["password"])
    assert status == 200 and 'data-code-digits="6"' in page, page[:800]
    assert re.search(r'Signing in as\s*<b[^>]*>' + re.escape(ADMINISTRATOR["email"]) + "</b>", page)
    assert '<label for="otp"' in page and re.search(r'<input id="otp" name="otp"[^>]*aria-describedby="otp-hint"', page)
    form = html.unescape(re.search(r'<form[^>]*id="kc-otp-login-form"[^>]*action="([^"]+)"', page).group(1))
    # Keycloak takes a code once: the next one is needed when the set-up used this half minute's
    time.sleep(30 - time.time() % 30 + 1)
    status, headers, page = browser.request(form, {"otp": totp(secret)})
    assert status == 302 and headers["Location"].startswith(f"{PUBLIC}/auth/callback?"), page[:800]
