#!/usr/bin/env python3
"""The web setup end to end in a real browser: suveryn-core's production setup page, served by nginx
with the appliance's real headers, against this repository's setup service, from Welcome to Complete
and the switch to the real site. On a DISPOSABLE Ubuntu 26.04 or 24.04 machine or container only, as root: it
writes /etc/suveryn, /etc/nginx, /var/lib/suveryn and /opt/suveryn/ui.

    apt-get install nginx
    python3 -m venv /opt/check && /opt/check/bin/pip install playwright && /opt/check/bin/playwright install chromium
    cd suveryn-core/packages/chat-ui && npm ci && npm run build && cp -r dist /opt/suveryn/ui
    export SUVERYN_CORE=<that suveryn-core>   (the setup says core's messages; not needed where core is at /opt/suveryn/core)
    /opt/check/bin/python setup/tests/browser_check.py [OUT_DIR]

The setup service runs as suveryn-setup with this script's own Python (sys.executable), so the virtual environment
is one that user can read, outside /root. On 26.04, Playwright 1.64 or later.

What stands in for the appliance: suveryn-provision (stand_in_provision.py: same steps, the real TLS and
nginx site), the outgoing-traffic check, the identity (a fixed UUID), the portal's key (a test key made
here), and a share's server (a listener on port 445 at this machine's own address).

    /opt/check/bin/python setup/tests/browser_check.py --real [OUT_DIR]

The same with the REAL provisioning (#37 part 6b): on a FRESH test GPU machine (the Pod) after
`suveryn-provision image`, never one with real documents or an earlier installation (it refuses
one). suveryn-provision first-boot runs as a test machine (--site test), and afterwards the
administrator from the screens signs in to the chat through Keycloak and `suveryn-provision verify`
runs. The administrator's password is made here and never printed. Provisioning takes as long as
the model download.

    /opt/check/bin/python setup/tests/browser_check.py --restore [OUT_DIR]

A replacement appliance restored from a backup, on the same kind of disposable machine as the first: Welcome,
Restore from a backup with a share and a recovery key file, the backup found, Restore, and the screen's end.
stand_in_restore.py stands in for suveryn-backup's find and check and for suveryn-provision restore, and does to the
web what the real restore does: the backup's site and certificate replace the setup's, without the setup locations,
so the page lost its API from the restore step on, as on the VM of 13 December 2026 (suveryn-tracker#366). Twice: a
restore that fails after the backup's settings came in, whose failure the screen must show, at the old address's /setup
too, after which the setup takes no answers; then one that succeeds,
whose screen must say "Do not turn off the appliance" until the restore is done, then "Backup restored" with the old
appliance's address, and setup close once it has been seen.
"""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import ssl
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
SETUP = HERE.parent
REPO = SETUP.parent
REAL = "--real" in sys.argv[1:]
RESTORE = "--restore" in sys.argv[1:]
_args = [a for a in sys.argv[1:] if a not in ("--real", "--restore")]
OUT = Path(_args[0] if _args else tempfile.mkdtemp(prefix="setup-check-"))
APPLIANCE = "7f3c9a2e-41b8-4d0e-9a6c-2e5d18b07f41"
NAME = socket.gethostname().split(".")[0]
HOST = f"{NAME}.local"
import secrets  # noqa: E402
PASSWORD = f"lantern {secrets.token_hex(8)} harbour" if REAL else "violet harbour lantern 47"
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(f"{'PASS' if ok else 'FAIL'} {name}{': ' + str(detail) if detail else ''}", flush=True)


def sh(*cmd, **kw):
    return subprocess.run([str(c) for c in cmd], check=True, capture_output=True, text=True, **kw).stdout


def ipv6() -> bool:
    try:
        socket.socket(socket.AF_INET6).close()
        return True
    except OSError:
        return False


def checkout() -> Path:
    """A copy of this repository where an appliance has it, /opt/suveryn/appliance (readable by the
    setup service's user). On a machine without IPv6 (some containers) its nginx sites don't listen
    on [::]: nginx refuses a site it can't fully listen for."""
    copy = Path("/opt/suveryn/appliance")
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(REPO, copy, ignore=shutil.ignore_patterns(".git", "mkosi.output", "mkosi.cache", "__pycache__"))
    if not ipv6():
        for t in (copy / "setup" / "nginx-setup-site.conf.template", copy / "reverse-proxy" / "suveryn.conf.template"):
            t.write_text("".join(line for line in t.read_text().splitlines(True) if "listen [::]" not in line))
        print("(no IPv6 here: the nginx sites run without their [::] listen lines)", flush=True)
    return copy


def served_as_scripts() -> None:
    """The setup page's scripts and styles come with their types: as text/plain (nosniff) the
    browser runs none of them and the page stays blank. Said at once, not after a long wait."""
    page = direct().open(urllib.request.Request("https://127.0.0.1/", headers={"Host": HOST}), timeout=30).read().decode()
    for pattern, want in ((r'<script[^>]+src="\.?/?(assets/[^"]+)"', "javascript"),
                          (r'<link rel="stylesheet"[^>]+href="\.?/?(assets/[^"]+)"', "text/css")):
        m = re.search(pattern, page)
        if not m:
            continue
        r = direct().open(urllib.request.Request(f"https://127.0.0.1/{m.group(1)}", headers={"Host": HOST}), timeout=30)
        ctype = r.headers.get("Content-Type", "")
        if want not in ctype:
            sys.exit(f"browser_check.py: nginx serves {m.group(1)} as {ctype!r}, not {want}: the browser won't use it "
                     "(nosniff). Its types don't reach the site: see /etc/nginx/mime.types and the site's include.")
    print("(the page's scripts and styles come with their types)", flush=True)


def machine() -> dict:
    """The disposable machine as an appliance would be at its first start."""
    global SETUP, HERE
    if os.geteuid() != 0:
        sys.exit("browser_check.py: as root, on a disposable machine")
    if REAL:  # before anything is written
        for done in ("/etc/suveryn/gateway-oidc.env", "/etc/suveryn/setup-complete", "/var/lib/suveryn/.first-boot-done"):
            if Path(done).exists():
                sys.exit(f"browser_check.py --real: {done} exists: this machine was provisioned before. Use a fresh one.")
    run_from = checkout()
    SETUP, HERE = run_from / "setup", run_from / "setup" / "tests"
    subprocess.run(["nginx", "-s", "quit"], capture_output=True)
    for line in subprocess.run(["ps", "-eo", "pid,comm,args"], capture_output=True, text=True).stdout.splitlines():
        pid, comm, args = (line.split(None, 2) + ["", ""])[:3]
        if comm in ("python3", "runuser") and re.search(r"suveryn-setup (serve|watch)", args):
            os.kill(int(pid), 15)  # an earlier run's
    time.sleep(0.5)
    if REAL:
        for path in ("/var/lib/suveryn/setup", "/etc/suveryn/nginx-setup.conf", "/etc/suveryn/tls/setup-cert.pem",
                     "/etc/nginx/sites-available/suveryn", "/run/suveryn/setup"):
            # Only setup's own: not all of /run/suveryn (the backup service's request folders are there), and not
            # a sites-enabled link that points to the data partition, as the stick lays it out (VM regression of
            # 29 October, finding 16).
            shutil.rmtree(path, ignore_errors=True) if Path(path).is_dir() and not Path(path).is_symlink() else Path(path).unlink(missing_ok=True)
        enabled = Path("/etc/nginx/sites-enabled/suveryn")
        if enabled.is_symlink() and not os.readlink(enabled).startswith("/var/"):
            enabled.unlink()
    for path in () if REAL else ("/etc/suveryn", "/var/lib/suveryn/setup", "/etc/nginx/sites-available/suveryn",
                 "/etc/nginx/sites-enabled/suveryn", "/run/suveryn"):
        shutil.rmtree(path, ignore_errors=True) if Path(path).is_dir() and not Path(path).is_symlink() else Path(path).unlink(missing_ok=True)
    Path("/etc/suveryn/tls").mkdir(parents=True, exist_ok=True)
    ident = Path("/var/lib/suveryn/identity")
    ident.mkdir(parents=True, exist_ok=True)
    (ident / "identity.json").write_text(json.dumps({"uuid": APPLIANCE, "fingerprint": "42a9e1f0" * 8}))
    subprocess.run(["useradd", "--system", "--user-group", "--no-create-home", "--shell", "/usr/sbin/nologin",
                    "suveryn-setup"], capture_output=True)
    keys = run_from / "support" / "portal-keys"   # where the setup service looks by default
    keys.mkdir(parents=True, exist_ok=True)
    sh("openssl", "genpkey", "-algorithm", "ed25519", "-out", OUT / "portal.key")
    sh("openssl", "pkey", "-in", OUT / "portal.key", "-pubout", "-out", keys / "portal.pem")
    tool = run_from / "support" / "suveryn-manifest"
    for name, appliance in (("manifest.yaml", APPLIANCE), ("other.yaml", APPLIANCE.replace("7f3c", "0000"))):
        sh(tool, "make", OUT / name, "--appliance", appliance, "--edition", "Sūveryn Enterprise", "--users", "15",
           "--valid-until", "2027-09-30", "--next-check-in", "2026-12-31", "--connectors", "3", "--playbooks", "4")
        sh(tool, "sign", OUT / name, "--key-file", OUT / "portal.key")
    check_tool = run_from / "network-mode-check"
    check_tool.write_text("#!/bin/sh\necho '{\"passed\": true, \"summary\": \"only approved destinations reachable (stand-in)\"}'\n")
    check_tool.chmod(0o755)
    if os.environ.get("SUVERYN_CORE"):  # one list of messages, core's: where this machine has no /opt/suveryn/core
        os.environ["SUVERYN_CORE_MESSAGES"] = str(Path(os.environ["SUVERYN_CORE"]) / "packages/harness/src/suveryn_harness/messages.py")
    # A test site either way: where this machine's own nginx.conf doesn't load sites-enabled/ (RunPod's),
    # provision adds the line (suveryn-tracker#225).
    env = {**os.environ, "SUVERYN_PROVISION": str(HERE / "stand_in_provision.py"), "SUVERYN_SETUP_SITE": "test",
           "SUVERYN_NETWORK_MODE_TOOL": str(check_tool), "STAND_IN_FAIL_AT": "Keycloak", "SUVERYN_SETUP_SEEN_DONE_WAIT": "60"}
    if RESTORE:  # the restore's tools stood in for (stand_in_restore.py)
        env |= {"SUVERYN_PROVISION": str(HERE / "stand_in_restore.py"), "SUVERYN_BACKUP_TOOL": str(HERE / "stand_in_restore.py")}
    if REAL:  # the real suveryn-provision first-boot and outgoing-traffic check, as a test machine
        env = {**os.environ, "SUVERYN_SETUP_SITE": "test", "SUVERYN_SETUP_SEEN_DONE_WAIT": "300"}
    # Its output to a file, not a pipe: without systemd, prepare starts nginx, which keeps it open.
    with open(OUT / "prepare.log", "w") as log:
        r = subprocess.run([sys.executable, SETUP / "suveryn-setup", "prepare"], env=env, stdin=subprocess.DEVNULL,
                           stdout=log, stderr=subprocess.STDOUT, timeout=600)
    if r.returncode != 0:
        sys.exit(f"prepare failed: {(OUT / 'prepare.log').read_text()[-800:]}")
    served_as_scripts()
    serve = subprocess.Popen(["runuser", "-u", "suveryn-setup", "--", sys.executable, "-I", SETUP / "suveryn-setup", "serve"],
                             env=env, stdout=open(OUT / "serve.log", "w"), stderr=subprocess.STDOUT)
    watch = subprocess.Popen([sys.executable, "-u", SETUP / "suveryn-setup", "watch"], env=env,
                             stdout=open(OUT / "watch.log", "w"), stderr=subprocess.STDOUT)
    # A share's server on the office's network: this machine's own address, port 445.
    ip = json.loads(sh("ip", "-j", "-4", "addr", "show", "scope", "global"))[0]["addr_info"][0]["local"]
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((ip, 445))
    listener.listen()
    def answer_share():
        try:
            while True:
                listener.accept()[0].close()
        except OSError:  # closed by main() between the restore's two runs
            pass
    threading.Thread(target=answer_share, daemon=True).start()
    time.sleep(1)
    return {"serve": serve, "watch": watch, "host": HOST, "connect": "127.0.0.1", "address": ip, "share": ip,
            "appliance": APPLIANCE, "manifest": OUT / "manifest.yaml", "other": OUT / "other.yaml", "out": OUT,
            "answers": Path("/var/lib/suveryn/setup/answers"), "fails_once": not REAL, "slow": 90 if REAL else 1,
            "listener": listener}


def direct():
    """Straight to this machine (no proxy), trusting its setup certificate as the browser was told to."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                       urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))


VIOLATIONS = """window.__csp = []; document.addEventListener('securitypolicyviolation',
  e => window.__csp.push(e.violatedDirective + ' ' + e.blockedURI));"""


def flow(browser, m):
    """The screens from Welcome to Complete. `m`: host (<name>.local), connect (the address the browser and
    the header check reach it at), address (shown on Network), share (a share server on the office's
    network), appliance (its ID), manifest and other (manifests for it and for another appliance), out
    (screenshots), answers (the answers folder, when this machine can read it; None for a VM)."""
    HOST, OUT = m["host"], m["out"]
    ctx = browser.new_context(ignore_https_errors=True, accept_downloads=True, locale="en-GB")
    ctx.add_init_script(VIOLATIONS)
    pg = ctx.new_page()
    m["page"] = pg  # for browse() to show where it stopped
    errors, console = [], []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda msg: console.append(f"{msg.type}: {msg.text}"))
    m["console"] = console
    pg.goto(f"https://{HOST}/")
    pg.locator("h1").first.wait_for(timeout=min(m.get("slow", 1), 4) * 30000)  # the page itself: never long
    if m.get("language"):  # the language chosen at installation; the rest of the flow is in English
        lang = pg.evaluate("document.documentElement.lang")
        check("the screens open in the language chosen at installation", lang.startswith(m["language"]), lang)
        if not lang.startswith("en"):
            pg.locator(".ui-select-button").click()
            pg.get_by_role("option", name="English").click()
    pg.get_by_role("heading", name="Set up your sūveryn appliance", level=1).wait_for()
    r = direct().open(urllib.request.Request(f"https://{m['connect']}/", headers={"Host": HOST}), timeout=10)
    csp = r.headers.get("Content-Security-Policy", "")
    check("the setup page has the strict CSP and the security headers", "style-src 'self'" in csp
          and r.headers.get("X-Frame-Options") == "DENY" and r.headers.get("Strict-Transport-Security"))
    pg.get_by_role("button", name="Get started").click()

    pg.get_by_role("heading", name="Network", level=1).wait_for()
    check("Network shows the address in use", m["address"] in pg.content(), m["address"])
    pg.get_by_role("button", name="Continue").click()

    pg.get_by_role("heading", name="Administrator account", level=1).wait_for()
    pg.locator("input[name=name]").fill("Lotte Verbeke")
    pg.locator("input[name=email]").fill("lotte@firm.example")
    pg.locator("input[name=password]").fill(PASSWORD)
    pg.locator("input[name=confirm]").fill(PASSWORD)
    pg.get_by_role("button", name="Continue").click()

    pg.get_by_role("heading", name="Certificate", level=1).wait_for()
    if m["answers"]:
        check("the administrator's password is on the appliance once, readable by the setup service only",
              oct(os.stat(m["answers"] / "administrator-password").st_mode & 0o777) == "0o600")
    # The office's own certificate, with a key that isn't its own: the appliance refuses it.
    certs = OUT / "certs"
    certs.mkdir(exist_ok=True)
    sh("openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "30",
       "-subj", f"/CN={HOST}", "-addext", f"subjectAltName=DNS:{HOST}", "-keyout", certs / "a.key", "-out", certs / "a.crt")
    sh("openssl", "genpkey", "-algorithm", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", certs / "b.key")
    pg.get_by_text("Use your own certificate").click()
    for i, f in enumerate(("a.crt", "b.key")):
        with pg.expect_file_chooser() as fc:
            pg.locator(".ui-file").nth(i).get_by_role("button").click()
        fc.value.set_files(certs / f)
    pg.get_by_role("button", name="Continue").click()
    msg = pg.get_by_text("This key doesn't belong to the certificate.")
    msg.wait_for()
    check("Certificate: the appliance's refusal (a key that isn't the certificate's) shows under the field", msg.is_visible())
    pg.get_by_text("Generate a self-signed certificate").click()
    pg.get_by_role("button", name="Continue").click()

    pg.get_by_role("heading", name="Support agreement", level=1).wait_for()
    check("Support shows the appliance's ID for registration", m["appliance"] in pg.content())
    drop = pg.locator("input[type=file]").first
    drop.set_input_files(m["other"])
    other = pg.get_by_text("This manifest is for another appliance.")
    other.wait_for()
    check("Support: a manifest for another appliance is refused by the appliance", other.is_visible())
    pg.locator("input[type=file]").first.set_input_files(m["manifest"])
    pg.get_by_text("Sūveryn Enterprise").first.wait_for()
    check("Support: the signed manifest for this appliance is accepted and shown", True)
    pg.get_by_role("button", name="Continue").click()

    pg.get_by_role("heading", name="Backups", level=1).wait_for()
    pg.get_by_text("Network share", exact=True).click()
    pg.locator("input[name=address]").fill("\\\\8.8.8.8\\backups")
    pg.get_by_role("button", name="Test connection").click()
    pg.get_by_text("This address isn't on your own network.").wait_for()
    check("Backups: a share outside the office's network is refused", True)
    pg.locator("input[name=address]").fill(f"\\\\{m['share']}\\backups")
    pg.locator("input[name=user]").fill("backup-suveryn")
    pg.locator("input[name=password]").fill("share secret 1")
    pg.get_by_role("button", name="Test connection").click()
    pg.locator(".setup-test-status[data-state=ok]").wait_for()
    check("Backups: a share on the office's network is reached", True)
    with pg.expect_download() as dl:
        pg.get_by_role("button", name="Download the recovery key").click()
    key = Path(dl.value.path()).read_text()
    pg.locator(".ui-checkbox").click()
    pg.get_by_role("button", name="Continue").click()

    pg.get_by_role("heading", name="Review", level=1).wait_for()
    recipient = re.search(r"# public key: (age1\S+)", key).group(1)
    state = json.loads(direct().open(urllib.request.Request(f"https://{m['connect']}/setup/v1/state",
                                                            headers={"Host": HOST}), timeout=10).read())
    secret_kept = m["answers"] and any("AGE-SECRET" in p.read_text(errors="ignore") for p in m["answers"].iterdir())
    check("only the recovery key's public half reached the appliance",
          state["answers"]["backups"]["recipient"] == recipient and "AGE-SECRET-KEY" not in json.dumps(state)
          and not secret_kept)
    pg.screenshot(path=OUT / "6-review.png", full_page=True)
    pg.get_by_role("button", name="Start provisioning").click()

    if m.get("fails_once", True):
        # The stand-in fails once at Keycloak: the screen says so and offers Try again.
        pg.get_by_role("button", name="Try again").wait_for(timeout=m.get("slow", 1) * 30000)
        check("Provisioning: a failed step is shown with Try again",
              pg.locator("[data-state=failed]").count() >= 1)
        pg.screenshot(path=OUT / "7-failed.png", full_page=True)
        pg.get_by_role("button", name="Try again").click()
    pg.get_by_role("heading", name="Setup complete", level=1).wait_for(timeout=m.get("slow", 1) * 60000)
    check("Provisioning runs to Complete through the switch to the real nginx site", True)
    check("Complete shows the sign-in address", f"https://{HOST}" in pg.content())
    pg.screenshot(path=OUT / "8-complete.png", full_page=True)
    check("no CSP violations and no script errors on any screen",
          pg.evaluate("window.__csp.length") == 0 and not errors, f"{pg.evaluate('window.__csp')} {errors}")
    ctx.close()
    if REAL:
        signed_in(browser, m)


def signed_in(browser, m):
    """The administrator from the screens signs in to the chat through Keycloak, once setup has closed."""
    for _ in range(60):
        if Path("/etc/suveryn/setup-complete").exists():
            break
        time.sleep(5)
    ctx = browser.new_context(ignore_https_errors=True, locale="en-GB")
    pg = ctx.new_page()
    try:
        pg.goto(f"https://{m['host']}/")
        pg.locator("#username").wait_for(timeout=60000)
        pg.locator("#username").fill("lotte@firm.example")
        pg.locator("#password").fill(PASSWORD)
        pg.locator("#kc-login").click()
        pg.get_by_role("button", name="Account: Lotte Verbeke").wait_for(timeout=60000)  # her account in the chat's column, signed in
        check("the administrator from the screens signs in to the chat through Keycloak", True)
    except Exception as e:  # noqa: BLE001
        pg.screenshot(path=m["out"] / "9-sign-in.png", full_page=True)
        check("the administrator from the screens signs in to the chat through Keycloak", False, type(e).__name__)
    ctx.close()


KEY = f"# Sūveryn backup recovery key (fictional)\nAGE-SECRET-KEY-1{'Q' * 58}\n"
OLD_ADDRESS = "https://notary-brussels-01.local"  # stand_in_restore.py's backup


def restore_flow(browser, m):
    """Welcome, Restore from a backup, the backup found, Restore, and the end: the old appliance's address."""
    ctx = browser.new_context(ignore_https_errors=True, locale="en-GB")
    ctx.add_init_script(VIOLATIONS)
    pg = ctx.new_page()
    m["page"] = pg
    errors, console = [], []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda msg: console.append(f"{msg.type}: {msg.text}"))
    m["console"] = console
    pg.goto(f"https://{m['host']}/")
    pg.get_by_role("heading", name="Set up your sūveryn appliance", level=1).wait_for()
    pg.get_by_role("button", name="Restore from a backup").click()
    pg.get_by_role("heading", name="Restore from a backup", level=1).wait_for()
    pg.get_by_text("The share on your own network the old appliance wrote to.").click()
    pg.locator("input[name=address]").fill(f"\\\\{m['share']}\\backups")
    pg.locator("input[name=user]").fill("backup-suveryn")
    pg.locator("input[name=password]").fill("share secret 1")
    key = OUT / "recovery-key.txt"
    key.write_text(KEY)
    with pg.expect_file_chooser() as fc:
        pg.locator(".ui-file").first.get_by_role("button").click()
    fc.value.set_files(key)
    pg.get_by_role("button", name="Find the backup").click()
    pg.get_by_role("heading", name="Restore this backup?", level=1).wait_for(timeout=60000)
    check("the backup is found and checked with the key before anything is replaced", True)
    pg.screenshot(path=OUT / "r2-confirm.png", full_page=True)
    fails = bool(os.environ.get("STAND_IN_RESTORE_FAIL_AT"))
    # A second browser that trusts the setup's own certificate only, as a person's does after accepting it: at the
    # restore step the old appliance's certificate comes in, and it loses the page.
    spki = subprocess.run("openssl x509 -in /etc/suveryn/tls/setup-cert.pem -pubkey -noout | openssl pkey -pubin -outform der"
                          " | openssl dgst -sha256 -binary | base64", shell=True, capture_output=True, text=True).stdout.strip()
    strict = None if fails else browser.browser_type.launch(args=[
        f"--host-resolver-rules=MAP {m['host']} {m['connect']}, MAP {OLD_ADDRESS.split('//')[1]} {m['connect']}",
        "--no-proxy-server", f"--ignore-certificate-errors-spki-list={spki}"],
        env={k: v for k, v in os.environ.items() if "proxy" not in k.lower()})
    pg.get_by_role("button", name="Restore", exact=True).click()
    pg.get_by_role("heading", name="Restoring the backup", level=1).wait_for()
    if strict:
        other = strict.new_page(locale="en-GB")
        other.goto(f"https://{m['host']}/")
        other.get_by_role("heading", name="Restoring the backup", level=1).wait_for()
    # Until the restore has ended, the screen keeps "Do not turn off the appliance": sampled against the appliance's
    # own record of it (restore.json). The page loses its API at the restore step; the appliance puts it back.
    record = Path("/var/lib/suveryn/setup/restore.json")
    end = pg.get_by_role("heading", name="Backup restored").or_(pg.get_by_text("The restore stopped"))
    early, ended = [], False
    for _ in range(240):
        if end.count():
            ended = True
            break
        state = (json.loads(record.read_text()) if record.exists() else {}).get("state")
        if state == "restoring" and not pg.get_by_text("Do not turn off the appliance").count():
            early.append(state)
        time.sleep(0.5)
    pg.screenshot(path=OUT / f"r3-end{'-failed' if fails else ''}.png", full_page=True)
    body = pg.inner_text("body")
    if fails:
        check("a restore that fails after the backup's settings came in shows its failure: contact the partner, no Try "
              "again", ended and "The restore stopped" in body and "contact your partner" in body
              and pg.get_by_role("button", name="Try again").count() == 0, "" if ended else body[:300].replace("\n", " | "))
        old = ctx.new_page()
        old.goto(f"{OLD_ADDRESS}/setup")
        try:
            old.get_by_text("The restore stopped").wait_for(timeout=30000)
        except Exception:  # noqa: BLE001 - said below
            pass
        text = old.inner_text("body")
        check("the failure shows at the old address's /setup too, and its / is the chat", "The restore stopped" in text
              and "setup" not in (direct().open(urllib.request.Request("https://127.0.0.1/", headers={"Host": OLD_ADDRESS.split("//")[1]}),
                                                timeout=10).read().decode(errors="replace").split("<title>")[1].split("</title>")[0].lower()),
              text[:200].replace("\n", " | "))
    else:
        check("the restore's screen shows its end: Backup restored, with the old appliance's address", ended
              and "Backup restored" in body and OLD_ADDRESS in body, "" if ended else body[:300].replace("\n", " | "))
    check("until the restore ended the screen said not to turn the appliance off, and not after", not early
          and "Do not turn off the appliance" not in body, f"{len(early)} samples without it while restoring")
    if strict:
        try:
            other.get_by_text("This page lost contact with the appliance").wait_for(timeout=30000)
        except Exception:  # noqa: BLE001 - said below
            pass
        other.screenshot(path=OUT / "r3-lost-contact.png", full_page=True)
        text = other.inner_text("body")
        check("a browser that trusts only the setup's certificate loses the page at the restore step: it says so, where "
              "the end shows (the old address's /setup), and still not to turn the appliance off",
              "This page lost contact with the appliance" in text and f"{OLD_ADDRESS}/setup" in text
              and "Do not turn off the appliance" in text, text[:300].replace("\n", " | "))
        strict.close()
    check("no CSP violations and no script errors on any screen",
          pg.evaluate("window.__csp.length") == 0 and not errors, f"{pg.evaluate('window.__csp')} {errors}")
    ctx.close()


def after_restore(m):
    if os.environ.get("STAND_IN_RESTORE_FAIL_AT"):
        check("after it the setup's page and API stay at /setup for the failure, and the key is forgotten",
              Path("/etc/suveryn/nginx-setup-api.conf").exists() and not Path("/etc/suveryn/nginx-setup.conf").exists()
              and not (m["answers"] / "recovery-key").exists())
        return
    for _ in range(60):
        if not m["answers"].exists() and not Path("/etc/suveryn/nginx-setup.conf").exists():
            break
        time.sleep(1)
    check("setup closes once Backup restored was seen: setup-complete there, the setup locations, the key and the "
          "answers gone", Path("/etc/suveryn/setup-complete").exists() and not Path("/etc/suveryn/nginx-setup.conf").exists()
          and not Path("/etc/suveryn/nginx-setup-api.conf").exists() and not m["answers"].exists()
          and not Path("/etc/suveryn/tls/setup-cert.pem").exists())


def after(m):
    for _ in range(30):
        if Path("/etc/suveryn/setup-complete").exists():
            break
        time.sleep(1)
    check("setup closes: setup-complete written, setup locations and answers gone",
          Path("/etc/suveryn/setup-complete").exists() and not Path("/etc/suveryn/nginx-setup.conf").exists()
          and not Path("/var/lib/suveryn/setup/answers").exists() and not Path("/etc/suveryn/tls/setup-cert.pem").exists())
    def get(path):
        try:
            r = direct().open(urllib.request.Request(f"https://127.0.0.1{path}", headers={"Host": HOST}), timeout=10)
            return r.status, r.read().decode(errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, ""
    status, body = get("/")
    check("afterwards / is the chat, and the setup page and API are gone",
          status == 200 and "setup" not in re.search(r"<title>(.*?)</title>", body).group(1).lower()
          and get("/setup.html")[0] == 404 and get("/setup/v1/state")[0] == 404, status)
    kept = json.loads(Path("/etc/suveryn/setup-answers.json").read_text())
    check("what was chosen is kept without secrets", kept["support"]["edition"] == "Sūveryn Enterprise"
          and PASSWORD not in json.dumps(kept) and "share secret 1" not in json.dumps(kept))
    check("the share's password is kept for the backup service, root only",
          oct(os.stat("/etc/suveryn/backups-share.secret").st_mode & 0o777) == "0o600")
    if REAL:
        r = subprocess.run([sys.executable, REPO / "provision" / "suveryn-provision", "verify"], capture_output=True, text=True)
        (OUT / "verify.log").write_text(r.stdout + r.stderr)
        check("suveryn-provision verify passes after the web setup", r.returncode == 0, f"log: {OUT / 'verify.log'}")


def main():
    if REAL and RESTORE:
        sys.exit("browser_check.py: --restore stands in for the restore; the real one is the regression round's")
    OUT.mkdir(parents=True, exist_ok=True)
    if RESTORE:  # a restore that fails late, then one that succeeds, each on the machine as it was before
        os.environ["STAND_IN_RESTORE_FAIL_AT"] = "Verify"
    m = machine()
    try:
        if RESTORE:
            browse(m)
            after_restore(m)
            m["serve"].terminate()
            m["watch"].terminate()
            m["listener"].shutdown(socket.SHUT_RDWR)  # wakes its accept(), so the port is free for the next run
            m["listener"].close()
            del os.environ["STAND_IN_RESTORE_FAIL_AT"]
            m = machine()
        browse(m)
        after_restore(m) if RESTORE else after(m)
    finally:
        m["serve"].terminate()
        m["watch"].terminate()
    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed; screenshots and logs in {OUT}")
    return 1 if failed else 0


def browse(m):
    with sync_playwright() as p:
        # The browser reaches the appliance at m["connect"] (some test machines send everything else through a proxy).
        # The old appliance's name (a restore's) answers here too, as it does once the restore has taken it.
        rules = f"MAP {m['host']} {m['connect']}, MAP {OLD_ADDRESS.split('//')[1]} {m['connect']}"
        browser = p.chromium.launch(args=[f"--host-resolver-rules={rules}", "--no-proxy-server"],
                                    env={k: v for k, v in os.environ.items() if "proxy" not in k.lower()})
        try:
            restore_flow(browser, m) if RESTORE else flow(browser, m)
        except Exception:
            pg = m.get("page")
            if pg and not pg.is_closed():  # where it stopped: a screenshot, the page's text and console
                pg.screenshot(path=m["out"] / "stopped.png", full_page=True)
                (m["out"] / "stopped.txt").write_text(pg.inner_text("body") + "\n\n" + "\n".join(m.get("console", [])))
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    sys.exit(main())
