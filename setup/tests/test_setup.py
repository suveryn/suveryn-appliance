"""The web setup's appliance side (setup/suveryn-setup): the checks behind each screen, the API as the
screens call it, and provisioning with its hand-over, with stand-ins for suveryn-provision and the
outgoing-traffic check. Any machine with openssl:

    python3 -m pytest setup/tests

The screens against this service in a real browser, through nginx: setup/README.md, "Testing".
"""

import base64
import datetime
import importlib.machinery
import importlib.util
import json
import time
import os
import re
import stat
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent
REPO = HERE.parent
CORE = Path(os.environ.get("SUVERYN_CORE", REPO.parent / "suveryn-core"))
# One list of messages, suveryn-core's (suveryn-tracker#141): the service loads core's module, so these tests need
# a suveryn-core checkout whose registry has the setup area.
CORE_MESSAGES = CORE / "packages" / "harness" / "src" / "suveryn_harness" / "messages.py"
if not CORE.is_dir():
    pytest.skip(f"no suveryn-core checkout at {CORE} (set SUVERYN_CORE): the web setup says core's messages",
                allow_module_level=True)
if not CORE_MESSAGES.exists() or '"setup"' not in CORE_MESSAGES.with_suffix(".json").read_text(encoding="utf-8"):
    pytest.skip(f"the suveryn-core at {CORE} is from before the web setup's messages (suveryn-tracker#141)",
                allow_module_level=True)
APPLIANCE = "7f3c9a2e-41b8-4d0e-9a6c-2e5d18b07f41"
# A throwaway age recipient (age-keygen, as in suveryn-core's screens.test.ts). Not used anywhere.
RECIPIENT = "age166srcke2l538za388de4cly32dhk96rg8yp6ckng0962fderf3yq64whup"
GOOD_PASSWORD = "lantern orchard ribbon 42"


def load(tmp: Path, **env):
    """A fresh copy of the tool whose folders are all under tmp."""
    defaults = {"SUVERYN_SETUP_TEST": "on", "SUVERYN_SETUP_DIR": tmp / "setup", "SUVERYN_ETC": tmp / "etc",
                "SUVERYN_VAR": tmp / "var", "SUVERYN_NGINX": tmp / "nginx", "SUVERYN_LOGS": tmp / "log",
                "SUVERYN_SETUP_WORK": tmp / "run", "SUVERYN_SETUP_SEEN_DONE_WAIT": "5", "SUVERYN_SETUP_RESTORE_SEEN_WAIT": "0",
                "SUVERYN_SETUP_SHARE_TIMEOUT": "0.5", "SUVERYN_PORTAL_KEYS": tmp / "portal-keys",
                "SUVERYN_CORE_MESSAGES": CORE_MESSAGES}
    for k, v in {**defaults, **env}.items():
        os.environ[k] = str(v)
    loader = importlib.machinery.SourceFileLoader("suveryn_setup", str(HERE / "suveryn-setup"))
    spec = importlib.util.spec_from_loader("suveryn_setup", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    for d in (mod.STATE, mod.ANSWERS, mod.ETC / "tls", tmp / "portal-keys"):
        d.mkdir(parents=True, exist_ok=True)
    return mod


@pytest.fixture
def s(tmp_path, monkeypatch):
    before = {k: v for k, v in os.environ.items() if k.startswith("SUVERYN_")}  # put back after: other folders' tests read them
    mod = load(tmp_path)
    facts = {"name": "notary-brussels-01", "language": "nl", "appliance": {"id": APPLIANCE, "fingerprint": "ab" * 32},
             "models": ["Qwen3.8-27B"]}
    (mod.STATE / "facts.json").write_text(json.dumps(facts))
    monkeypatch.setattr(mod, "network", lambda: {"address": "192.168.1.50/24", "dhcp": True, "gateway": "192.168.1.1",
                                                  "dns": "192.168.1.1"})
    monkeypatch.setattr(mod, "usb_disks", lambda: [{"id": "usb-SanDisk_Extreme_4C53", "name": "SanDisk Extreme",
                                                     "size_bytes": 1_000_204_886_016, "bus": "USB"}])
    yield mod
    for k in list(os.environ):
        if k.startswith("SUVERYN_"):
            del os.environ[k]
    os.environ.update(before)


# ---------------------------------------------------------------------------- the administrator
def said(e) -> dict:
    """The codes a refusal says, by field."""
    return {field: m["code"] for field, m in e.value.fields.items()}


REGISTRY = json.loads(CORE_MESSAGES.with_suffix(".json").read_text(encoding="utf-8"))["codes"]


def refused(code: str, status: int | None = None, **params) -> tuple[int, dict]:
    """A refusal as the API answers it: Problem Details, as suveryn-core's gateway does, from core's own list."""
    known = REGISTRY[code]
    assert status in (None, known["status"]), code
    return known["status"], {"type": f"urn:suveryn:problem:{code}", "title": known["title"], "status": known["status"],
                             "detail": known["title"], "kind": known["kind"], "code": code, "params": params}


def test_the_lengths_are_the_files(monkeypatch):
    """The check uses core's setup-limits.json, not numbers of its own: other limits, other answers, at the edge."""
    mod = load(Path("/tmp"))
    monkeypatch.setattr(mod, "LIMITS", {"name_max": 5, "email_max": 8, "password_min": 20, "password_max": 24})  # an 8-character address passes, a 9-character one not
    ok = mod.check_administrator({"name": "Annet", "email": "a@b.be", "password": "x7 Qz" * 4}, "notary-01")
    assert ok["name"] == "Annet"
    with pytest.raises(mod.Refused) as e:
        mod.check_administrator({"name": "Anneke", "email": "ann@bc.be", "password": "x7 Qz" * 4 + "a"}, "notary-01")
    assert said(e) == {"name": "request.invalid", "email": "setup.email_invalid"}
    with pytest.raises(mod.Refused) as e:
        mod.check_administrator({"name": "Anne", "email": "a@b.be", "password": "x7 Qz" * 5}, "notary-01")
    assert said(e) == {"password": "request.invalid"}
    with pytest.raises(mod.Refused) as e:
        mod.check_administrator({"name": "Anne", "email": "a@b.be", "password": "x7 Qz" * 3 + "abcd"}, "notary-01")
    assert said(e) == {"password": "setup.password_too_short"}


def test_the_password_rules_are_the_screens():
    mod = load(Path("/tmp"))
    ok = mod.check_administrator({"name": " Anne  de Smet ", "email": "anne@office.be ", "password": GOOD_PASSWORD}, "notary-01")
    assert ok == {"name": "Anne de Smet", "email": "anne@office.be", "password": GOOD_PASSWORD}
    for answer, codes in [
        ({"name": "", "email": "anne", "password": "short"}, {"name": "setup.name_missing", "email": "setup.email_invalid",
                                                              "password": "setup.password_too_short"}),
        # too long is not "too short" and not "missing": what was sent isn't valid, and the code says no more
        # (suveryn-tracker#162; the screen is to limit both fields: #163)
        ({"name": "Anne", "email": "a@b.be", "password": "Zx9!" * 129}, {"password": "request.invalid"}),
        ({"name": "A" * 201, "email": "a@b.be", "password": GOOD_PASSWORD}, {"name": "request.invalid"}),
        ({"name": "Anne", "email": "a@b.be", "password": "adminadminadmin"}, {"password": "setup.password_common"}),
        ({"name": "Anne", "email": "a@b.be", "password": "aaaaaaaaaaaaaaaa"}, {"password": "setup.password_common"}),
        ({"name": "Anne", "email": "a@b.be", "password": "abcdefghijklmnop"}, {"password": "setup.password_common"}),
        ({"name": "Anne Vermeulen", "email": "a@b.be", "password": "my vermeulen secret 9"}, {"password": "setup.password_personal"}),
        ({"name": "Anne", "email": "jansens@b.be", "password": "Jansens and more words"}, {"password": "setup.password_personal"}),
        ({"name": "Anne", "email": "a@b.be", "password": "the notary office secret"}, {"password": "setup.password_personal"}),
    ]:
        with pytest.raises(mod.Refused) as e:
            mod.check_administrator(answer, "notary-01")
        assert said(e) == codes, answer


def test_the_common_password_list_is_the_screens(tmp_path):
    ts = CORE / "packages" / "chat-ui" / "src" / "setup" / "administrator.ts"
    if not ts.exists():
        pytest.skip(f"no suveryn-core checkout at {CORE} (set SUVERYN_CORE)")
    listed = set(re.findall(r'"([^"]+)"', re.search(r"const COMMON = new Set\(\[(.*?)\]\)", ts.read_text(), re.S).group(1)))
    assert listed == load(tmp_path).COMMON_PASSWORDS
    # the lengths: one file in core, which the screen and this service both read (suveryn-tracker#163)
    assert re.search(r'^import LIMITS from "[./]*/harness/src/suveryn_harness/setup-limits\.json";$', ts.read_text(), re.M)
    assert load(tmp_path).LIMITS == json.loads((CORE_MESSAGES.parent / "setup-limits.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------- the certificate
def openssl(*args, cwd):
    subprocess.run(["openssl", *map(str, args)], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def certs(tmp_path):
    """An office CA, and certificates from it: right, for another name, expired; a stranger's key."""
    d = tmp_path / "certs"
    d.mkdir()
    openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "30",
            "-subj", "/CN=Office CA", "-keyout", "ca.key", "-out", "ca.crt", cwd=d)
    for name, san, days in (("good", "DNS:notary-brussels-01.local", 30), ("other", "DNS:intranet.office.be", 30),
                            ("wild", "DNS:*.local", 30), ("old", "DNS:notary-brussels-01.local", None)):
        openssl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-subj", f"/CN={name}",
                "-keyout", f"{name}.key", "-out", f"{name}.csr", cwd=d)
        (d / f"{name}.ext").write_text(f"subjectAltName={san}\n")
        if days:
            openssl("x509", "-req", "-in", f"{name}.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial",
                    "-days", days, "-extfile", f"{name}.ext", "-out", f"{name}.crt", cwd=d)
        else:  # openssl 3.0's x509 can't back-date; its ca command can
            (d / "index.txt").write_text("")
            (d / "ca.cnf").write_text("[ca]\ndefault_ca=x\n[x]\ndatabase=index.txt\nnew_certs_dir=.\nserial=serial\n"
                                      "default_md=sha256\npolicy=p\ncopy_extensions=none\n[p]\ncommonName=supplied\n")
            (d / "serial").write_text("1000\n")
            openssl("ca", "-batch", "-config", "ca.cnf", "-cert", "ca.crt", "-keyfile", "ca.key", "-in", f"{name}.csr",
                    "-startdate", "20200101000000Z", "-enddate", "20200102000000Z", "-extfile", f"{name}.ext",
                    "-out", f"{name}.crt", "-notext", cwd=d)
    openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "30",
            "-subj", "/CN=Elsewhere CA", "-keyout", "x.key", "-out", "x.crt", cwd=d)
    openssl("pkey", "-in", "good.key", "-out", "locked.key", "-aes256", "-passout", "pass:secret", cwd=d)
    return {p.name: p.read_text() for p in d.iterdir() if p.is_file()}


def test_the_offices_certificate_is_checked_before_it_is_saved(s, certs):
    host = "notary-brussels-01.local"
    answer, files = s.check_certificate({"kind": "own", "certificate": certs["good.crt"], "key": certs["good.key"],
                                         "chain": certs["ca.crt"]}, host)
    assert answer["kind"] == "own" and answer["names"] == [host] and answer["issuer"] == "Office CA"
    assert answer["not_after"] == (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
    assert files["certificate.pem"].count(b"BEGIN CERTIFICATE") == 2 and b"PRIVATE KEY" in files["key.pem"]
    # A wildcard for .local covers the name; the chain may also come after the certificate in one file.
    assert s.check_certificate({"kind": "own", "certificate": certs["wild.crt"] + certs["ca.crt"], "key": certs["wild.key"]},
                               host)[0]["names"] == ["*.local"]
    for answer, codes in [
        ({"certificate": "nonsense", "key": certs["good.key"]}, {"certificate": "setup.not_a_certificate"}),
        ({"certificate": certs["good.crt"], "key": "nonsense"}, {"key": "setup.not_a_key"}),
        ({"certificate": certs["good.crt"], "key": certs["locked.key"]}, {"key": "setup.not_a_key"}),
        ({"certificate": certs["good.crt"], "key": certs["x.key"]}, {"key": "setup.key_mismatch"}),
        ({"certificate": certs["old.crt"], "key": certs["old.key"]}, {"certificate": "setup.certificate_expired"}),
        ({"certificate": certs["other.crt"], "key": certs["other.key"]}, {"certificate": "setup.certificate_name_mismatch"}),
        ({"certificate": certs["good.crt"], "key": certs["good.key"], "chain": certs["x.crt"]}, {"chain": "setup.chain_invalid"}),
        ({"certificate": certs["good.crt"], "key": certs["good.key"], "chain": "x" * 70000}, {"chain": "setup.not_a_certificate"}),
    ]:
        with pytest.raises(s.Refused) as e:
            s.check_certificate({"kind": "own", **answer}, host)
        assert said(e) == codes, codes


def test_the_appliances_own_certificate_names_the_name_and_the_address(s):
    assert s.check_certificate({"kind": "self-signed"}, "notary-brussels-01.local") == (
        {"kind": "self-signed", "names": ["notary-brussels-01.local", "192.168.1.50"]}, {})


# ---------------------------------------------------------------------------- support and backups
def test_a_manifest_is_taken_only_when_signed_for_this_appliance(s, tmp_path):
    key = tmp_path / "portal.key"
    subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", key], check=True)
    subprocess.run(["openssl", "pkey", "-in", key, "-pubout", "-out", tmp_path / "portal-keys" / "portal.pem"], check=True)
    m = s.manifests
    release = m.load("release", REPO / "bundles" / "suveryn-bundle-release")
    signed = m.sign(m.make(APPLIANCE, "Sūveryn Enterprise", 15, "2027-09-30", "2026-12-31", 3, 4), release.KeyFile(key))
    facts = s.App().facts()
    assert s.check_manifest(signed, facts) == {"edition": "Sūveryn Enterprise", "appliance_id": APPLIANCE, "users": 15,
                                                "valid_until": "2027-09-30", "next_check_in": "2026-12-31",
                                                "connectors": 3, "playbooks": 4}
    other = m.sign(m.make(APPLIANCE.replace("7f3c", "0000"), "Sūveryn Enterprise", 15, "2027-09-30", "2026-12-31"),
                   release.KeyFile(key))
    expired = m.sign(m.make(APPLIANCE, "Sūveryn Enterprise", 15, "2020-09-30", "2020-12-31"), release.KeyFile(key))
    for raw, code in ((signed.replace(b"users: 15", b"users: 50"), "setup.manifest_signature_invalid"),
                      (signed.split(b"signature:")[0], "setup.manifest_signature_invalid"), (other, "setup.manifest_other_appliance"),
                      (expired, "setup.manifest_expired"), (b"edition: [a, b]\n", "setup.not_a_manifest"),
                      (signed.replace(b"users: 15", b"users: '15'"), "setup.not_a_manifest"), (b"\xff\xfe", "setup.not_a_manifest")):
        with pytest.raises(s.Refused) as e:
            s.check_manifest(raw, facts)
        assert said(e) == {"_": code}, raw[:60]
    with pytest.raises(RuntimeError):  # an appliance without an id of its own: nobody planned for it, so a reference (#164)
        s.check_manifest(signed, {"appliance": None})


def test_a_manifest_is_valid_yaml(s):
    yaml = pytest.importorskip("yaml")
    raw = s.manifests.make(APPLIANCE, "Sūveryn Enterprise", 15, "2027-09-30", "2026-12-31", 3, 4)
    raw += b"signature: " + b"ab" * 32 + b" " + base64.b64encode(b"x" * 64) + b"\n"
    parsed = yaml.safe_load(raw)
    assert parsed["users"] == 15 and parsed["edition"] == "Sūveryn Enterprise" and parsed["appliance_id"] == APPLIANCE


def test_backups_need_a_real_recovery_key_and_a_disk_or_share_that_exists(s):
    usb = {"target": "usb", "disk": "usb-SanDisk_Extreme_4C53", "retention_days": 30, "recipient": RECIPIENT}
    assert s.check_backups(usb) == (usb, None)
    share = {"target": "share", "protocol": "smb", "address": "\\\\nas01\\backups", "user": "backup", "password": "pw",
             "retention_days": 90, "recipient": RECIPIENT}
    assert s.check_backups(share) == ({"target": "share", "protocol": "smb", "address": "\\\\nas01\\backups", "user": "backup",
                                       "retention_days": 90, "recipient": RECIPIENT}, "pw")
    assert s.check_backups({"target": "later"}) == ({"target": "later"}, None)
    assert s.check_backups({**share, "protocol": "nfs", "address": "nas01:/export/backups", "user": None, "password": None})[1] is None
    broken = RECIPIENT[:-1] + ("q" if RECIPIENT[-1] != "q" else "p")
    for answer, codes in [({**usb, "disk": "usb-Gone_1"}, {"disk": "backup.disk_gone"}),
                          ({**usb, "recipient": broken}, {"_": "request.invalid"}),
                          ({**usb, "recipient": "age1" + "q" * 10}, {"_": "request.invalid"}),
                          ({**usb, "retention_days": 7}, {"_": "request.invalid"}),
                          ({**share, "address": "nas01/backups"}, {"address": "backup.share_address_invalid"})]:
        with pytest.raises(s.Refused) as e:
            s.check_backups(answer)
        assert said(e) == codes, answer


def test_the_share_test_stays_on_the_offices_network(s):
    assert s.test_share({"protocol": "smb", "address": "backups"}) == {"ok": False, "message": {"kind": "refused", "code": "backup.share_address_invalid", "params": {}}}
    assert s.test_share({"protocol": "smb", "address": "\\\\8.8.8.8\\share"}) == {"ok": False, "message": {"kind": "refused", "code": "backup.share_not_local", "params": {}}}
    assert s.test_share({"protocol": "nfs", "address": "127.0.0.1:/x"}) == {"ok": False, "message": {"kind": "refused", "code": "backup.share_not_local", "params": {}}}
    assert s.test_share({"protocol": "nfs", "address": "10.255.255.1:/export"}) == {"ok": False, "message": {"kind": "refused", "code": "backup.share_unreachable", "params": {}}}


# ---------------------------------------------------------------------------- files
def test_files_are_written_through_a_rename_and_never_read_through_a_link(s, tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("root's secret")
    link = s.ANSWERS / "administrator-password"
    link.symlink_to(secret)
    with pytest.raises(OSError):
        s.read_file(link)
    s.write_file(link, "new")
    assert secret.read_text() == "root's secret" and not link.is_symlink() and link.read_text() == "new"
    assert stat.S_IMODE(link.stat().st_mode) == 0o600


# ---------------------------------------------------------------------------- the API
class Client:
    def __init__(self, port: int):
        self.base = f"http://127.0.0.1:{port}/setup/v1/"

    def __call__(self, method, path, body=None, ctype="application/json", headers=None):
        data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={
            "Host": "notary-brussels-01.local", **({"Content-Type": ctype} if data is not None else {}), **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read()
                return r.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw or b"null")
            except ValueError:
                return e.code, None


@pytest.fixture
def api(s):
    from http.server import ThreadingHTTPServer
    s.Handler.app = s.App()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), s.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield Client(httpd.server_address[1])
    httpd.shutdown()


def answer_everything(api):
    assert api("PUT", "answers/network", {"mode": "connected", "outgoing": "approved"}) == (204, None)
    assert api("PUT", "answers/administrator", {"name": "Anne de Smet", "email": "anne@office.be",
                                                "password": GOOD_PASSWORD}) == (204, None)
    assert api("PUT", "answers/certificate", {"kind": "self-signed"})[0] == 200
    assert api("PUT", "answers/support", {"skipped": True}) == (204, None)
    assert api("PUT", "answers/backups", {"target": "usb", "disk": "usb-SanDisk_Extreme_4C53", "retention_days": 30,
                                          "recipient": RECIPIENT}) == (204, None)


def test_the_screens_contract_is_answered(s, api):
    ts = CORE / "packages" / "chat-ui" / "src" / "setup" / "api.ts"
    if not ts.exists():
        pytest.skip(f"no suveryn-core checkout at {CORE} (set SUVERYN_CORE)")
    routes = re.findall(r"^ \*   (GET|PUT|POST)\s+setup/v1/(\S+)", ts.read_text(), re.M)
    assert len(routes) == 13
    for method, path in routes:
        assert f"{method} {path}" in s.WRITES or (method, path) in (("GET", "state"), ("GET", "provision"), ("GET", "restore")), path


def test_state_and_answers_survive_a_reload_and_secrets_never_come_back(s, api):
    status, state = api("GET", "state")
    assert status == 200 and state["name"] == "notary-brussels-01" and state["language"] == "nl"
    assert state["appliance"]["id"] == APPLIANCE and state["usb_disks"][0]["bus"] == "USB"
    assert state["answers"] == {} and state["provisioning"] is None
    answer_everything(api)
    _, state = api("GET", "state")
    assert state["answers"]["administrator"] == {"name": "Anne de Smet", "email": "anne@office.be"}
    assert GOOD_PASSWORD not in json.dumps(state)
    assert (s.ANSWERS / "administrator-password").read_text() == GOOD_PASSWORD
    assert stat.S_IMODE((s.ANSWERS / "administrator-password").stat().st_mode) == 0o600


def test_there_is_one_list_of_messages_and_it_is_cores(s, tmp_path):
    """Messages are codes (suveryn-tracker#141): this service keeps no list of its own. It says only codes of the
    registry in suveryn-core, says every code of the registry's setup area, and doesn't start without that core."""
    source = (HERE / "suveryn-setup").read_text(encoding="utf-8")
    used = set(re.findall(r'"((?:setup|request|system)\.[a-z_]+)"', source))
    used |= {f"setup.{c}" for c in re.findall(r'Refused\("([a-z_]+)"', (REPO / "support" / "suveryn-manifest").read_text())}  # the manifest tool's own codes: said with the setup area's name
    assert used <= set(REGISTRY), used - set(REGISTRY)
    assert {c for c in REGISTRY if c.startswith("setup.")} <= used, "a setup code of the registry that nothing here says"
    assert s.messages.CODES.keys() == REGISTRY.keys() and not hasattr(s, "SAYS")
    with pytest.raises(ValueError):
        s.message("setup.tomorrows_code")
    env = {**os.environ, "SUVERYN_CORE_MESSAGES": str(tmp_path / "no-core" / "messages.py")}
    r = subprocess.run([sys.executable, "-I", HERE / "suveryn-setup", "serve"], env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "suveryn-core's messages can't be loaded" in r.stderr
    old = tmp_path / "old-core" / "packages" / "harness" / "src" / "suveryn_harness"
    old.mkdir(parents=True)
    (old / "messages.py").write_text(CORE_MESSAGES.read_text(encoding="utf-8"), encoding="utf-8")
    before = json.loads(CORE_MESSAGES.with_suffix(".json").read_text(encoding="utf-8"))
    before["areas"].remove("setup")
    before["codes"] = {k: v for k, v in before["codes"].items() if not k.startswith("setup.")}
    (old / "messages.json").write_text(json.dumps(before), encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", HERE / "suveryn-setup", "serve"], env={**env, "SUVERYN_CORE_MESSAGES": str(old / "messages.py")},
                       capture_output=True, text=True)
    assert r.returncode != 0 and "needs a newer core" in r.stderr
    (old / "messages.json").write_text(CORE_MESSAGES.with_suffix(".json").read_text(encoding="utf-8"), encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", HERE / "suveryn-setup", "serve"], env={**env, "SUVERYN_CORE_MESSAGES": str(old / "messages.py")},
                       capture_output=True, text=True)
    assert r.returncode != 0 and "from before the setup's field lengths" in r.stderr  # no setup-limits.json beside it
    (old / "setup-limits.json").write_text('{"name_max": 200}', encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", HERE / "suveryn-setup", "serve"], env={**env, "SUVERYN_CORE_MESSAGES": str(old / "messages.py")},
                       capture_output=True, text=True)
    assert r.returncode != 0 and "setup-limits.json can't be read (not four whole numbers)" in r.stderr
    (old / "setup-limits.json").write_text('{"name_max": 200, "email_max": 254, "password_min": 20, "password_max": 16}', encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", HERE / "suveryn-setup", "serve"], env={**env, "SUVERYN_CORE_MESSAGES": str(old / "messages.py")},
                       capture_output=True, text=True)
    assert r.returncode != 0 and "least length is above its most" in r.stderr


def handed_over(folder: Path, ref: str) -> dict:
    """A reference handed over for Status (suveryn-tracker#295), as the gateway will read it."""
    return json.loads((folder / f"{ref}.json").read_text())


def test_a_failure_nobody_planned_for_gives_a_reference_the_log_has_and_never_its_message(s, api, capfd, monkeypatch, tmp_path):
    monkeypatch.setenv("SUVERYN_REFERENCES_DIR", str(tmp_path / "references"))

    def broken(a):
        raise RuntimeError("the administrator's password is hunter2-and-more")
    monkeypatch.setattr(s, "check_network", broken)
    status, body = api("PUT", "answers/network", {"mode": "connected", "outgoing": "all"})
    assert status == 500 and body["code"] == "system.internal" and body["kind"] == "internal"
    assert body["type"] == "urn:suveryn:problem:system.internal" and body["status"] == 500 and body["title"]
    ref = body["params"]["ref"]
    assert re.fullmatch(r"[2-9A-HJ-NP-Z]{4}-[2-9A-HJ-NP-Z]{4}", ref)
    log = capfd.readouterr().err
    line = next(ln for ln in log.splitlines() if f"internal {ref}" in ln)
    assert "PUT /setup/v1/answers/network" in line and "RuntimeError" in line and "broken" in line
    assert "hunter2" not in log
    entry = handed_over(tmp_path / "references", ref)  # for Status, with its log line and nothing of the message
    assert (entry["part"], entry["error"]) == ("setup", "RuntimeError") and "broken" in entry["where"]
    assert "hunter2" not in json.dumps(entry)
    assert api("PUT", "answers/network", {"mode": "connected", "outgoing": "all"})[1]["params"]["ref"] != ref
    assert api("GET", "state")[0] == 200  # one failed request never stops setup


def test_refusals_come_as_codes_by_field(api):
    assert api("PUT", "answers/administrator", {"name": "", "email": "x", "password": "y"}) == (
        422, {**refused("request.invalid")[1],
              "fields": {"name": {"kind": "refused", "code": "setup.name_missing", "params": {}},
                         "email": {"kind": "refused", "code": "setup.email_invalid", "params": {}},
                         "password": {"kind": "refused", "code": "setup.password_too_short", "params": {"min": 15}}}})
    assert api("POST", "manifest", b"not a manifest", "application/octet-stream") == refused("setup.not_a_manifest")
    assert api("POST", "provision", {}) == refused("setup.answers_missing", 409)


def test_only_the_appliances_own_page_can_call_it(api):
    assert api("PUT", "answers/network", {"mode": "connected", "outgoing": "all"},
               headers={"Origin": "https://evil.example"}) == refused("request.forbidden", 403)
    assert api("PUT", "answers/network", {"mode": "connected", "outgoing": "all"},
               headers={"Sec-Fetch-Site": "cross-site"}) == refused("request.forbidden", 403)
    assert api("PUT", "answers/network", b'{"mode":"connected","outgoing":"all"}', "text/plain") == refused("request.unsupported", 415)
    assert api("PUT", "answers/network", {"mode": "connected", "outgoing": "all"},
               headers={"Origin": "https://notary-brussels-01.local", "Sec-Fetch-Site": "same-origin"}) == (204, None)
    assert api("GET", "anything")[0] == 404 and api("DELETE", "state")[0] in (404, 501)
    assert api("PUT", "answers/network", b"x" * 400_000)[0] == 413


def test_provisioning_is_asked_for_once_and_answers_then_stay_as_they_are(s, api):
    answer_everything(api)
    status, p = api("POST", "provision")  # as the screen sends it: no body
    assert status == 200 and p["state"] == "running" and all(st["state"] == "waiting" for st in p["steps"])
    assert (s.ANSWERS / "start").exists()
    assert api("GET", "provision")[1]["state"] == "running"
    assert api("PUT", "answers/network", {"mode": "air-gapped", "outgoing": "approved"}) == refused("setup.provisioning_started", 409)
    assert api("POST", "provision", {})[1]["state"] == "running"


# ---------------------------------------------------------------------------- provisioning
FAKE_PROVISION = """#!/usr/bin/env python3
import json, sys, time
args = sys.argv[1:]
open(sys.argv[0] + ".args", "w").write(json.dumps(args))
admin = json.load(open(args[args.index("--administrator") + 1]))
assert admin["password"] == "%s", admin
for title in ["GPU licence check", "GPU memory check", "Network mode", "PostgreSQL 16 + pgvector", "Keycloak: host name, secrets and the production realm",
              "Model files (suveryn-core models/manifest.json)", "TLS certificate", "Verify"]:
    print("\\n== " + title, flush=True)
    print("   working", flush=True)
    if "%s" and title.startswith("%s"):
        if title == "Verify":  # a check fails, then an unrelated note is the last line (VM regression, finding 8)
            print("   FAIL Reader sandbox: the test PDF wasn't read", flush=True)
            print("   OK   Gateway: ready", flush=True)
            print("   Outgoing traffic: not checked (no appliance firewall here: a test machine)", flush=True)
            sys.exit(1)
        print("suveryn-provision: Keycloak didn't start", flush=True)
        sys.exit(1)
"""


@pytest.fixture
def fake_tools(s, tmp_path, monkeypatch):
    def make(fail_at=""):
        tool = tmp_path / "fake-provision"
        tool.write_text(FAKE_PROVISION % (GOOD_PASSWORD, fail_at, fail_at))
        tool.chmod(0o755)
        check = tmp_path / "fake-network-mode"
        check.write_text("#!/bin/sh\necho '{\"passed\": true, \"summary\": \"only approved destinations reachable\"}'\n")
        check.chmod(0o755)
        monkeypatch.setattr(s, "PROVISION", tool)
        monkeypatch.setattr(s, "NETWORK_MODE_TOOL", check)
        monkeypatch.setattr(s, "models_media", lambda work: None)
        return tool
    return make


def test_provisioning_reports_each_step_then_closes_setup_once_complete_was_shown(s, api, fake_tools):
    tool = fake_tools()
    answer_everything(api)
    api("POST", "provision", {})
    s.NGINX_SETUP.write_text("# setup locations")
    s.SETUP_CERT.write_text("cert")
    seen = []

    def browser():  # the screen polls, and sees Complete
        for _ in range(100):
            p = api("GET", "provision")[1]
            seen.append(p and p["state"])
            if p and p["state"] == "done":
                return
            threading.Event().wait(0.05)
    t = threading.Thread(target=browser)
    t.start()
    assert s.provision() == 0
    t.join()
    args = json.loads(Path(f"{tool}.args").read_text())
    assert args[:3] == ["first-boot", "--public-url", "https://notary-brussels-01.local"]
    assert args[args.index("--network-mode") + 1] == "connected" and args[args.index("--outbound") + 1] == "approved"
    assert args[args.index("--site") + 1] == "on-premises"
    assert not (s.ANSWERS.exists())                        # the password file with it
    assert not Path(args[args.index("--administrator") + 1]).exists()
    assert s.SETUP_COMPLETE.exists() and not s.NGINX_SETUP.exists() and not s.SETUP_CERT.exists()
    done = json.loads((s.STATE / "progress.json").read_text())
    assert done == {"state": "done", "outgoing": "limited", "steps": [{"id": i, "state": "done"} for i in s.STEPS]}
    kept = json.loads((s.ETC / "setup-answers.json").read_text())
    assert kept["administrator"] == {"name": "Anne de Smet", "email": "anne@office.be"} and GOOD_PASSWORD not in json.dumps(kept)
    assert json.loads((s.ETC / "backups.json").read_text())["recipient"] == RECIPIENT
    assert "done" in seen


def test_a_failed_step_is_reported_and_can_be_tried_again(s, api, fake_tools):
    fake_tools(fail_at="Keycloak")
    answer_everything(api)
    api("POST", "provision", {})
    assert s.provision() == 1
    p = api("GET", "provision")[1]
    assert p["state"] == "failed"
    assert [(st["id"], st["state"]) for st in p["steps"]] == [("database", "done"), ("signin", "failed"),
                                                              ("models", "waiting"), ("web", "waiting"), ("outgoing", "waiting")]
    # the screen gets a code and the step's id; provisioning's own English line is for whoever reads the file
    assert p["steps"][1]["message"] == {"kind": "unavailable", "code": "setup.provisioning_failed", "params": {"step": "signin"}}
    assert p["steps"][1]["detail"] == "suveryn-provision: Keycloak didn't start"
    assert not s.SETUP_COMPLETE.exists() and (s.ANSWERS / "administrator-password").exists()
    # Try again: running at once (the old failure doesn't flash back), then the runner takes over.
    assert api("POST", "provision", {})[1]["state"] == "running"
    assert api("GET", "provision")[1]["state"] == "running"


def test_answers_tampered_with_in_the_services_folder_stop_provisioning(s, api, fake_tools):
    fake_tools()
    answer_everything(api)
    api("POST", "provision", {})
    (s.ANSWERS / "administrator-password").write_text("short")
    assert s.provision() == 1
    assert json.loads((s.STATE / "progress.json").read_text())["steps"][0] == {
        "id": "database", "state": "failed", "message": {"kind": "refused", "code": "request.invalid", "params": {}}}


def test_a_failure_nobody_planned_for_in_the_answers_stops_provisioning_with_a_reference(s, api, fake_tools, monkeypatch):
    """Never a screen that spins: an appliance without an id of its own (#164) fails the first step with a reference."""
    fake_tools()
    answer_everything(api)
    api("POST", "provision", {})
    monkeypatch.setattr(s, "read_answers", lambda: (_ for _ in ()).throw(RuntimeError("this appliance has no id of its own")))
    assert s.provision() == 1
    step = json.loads((s.STATE / "progress.json").read_text())["steps"][0]
    assert step["state"] == "failed" and step["message"]["code"] == "system.internal" and step["message"]["params"]["ref"]


def test_a_failure_nobody_planned_for_while_provisioning_fails_its_step_with_a_reference(s, api, fake_tools, monkeypatch, capfd, tmp_path):
    """Never a screen that spins: an error past the answers (a models disk that can't be read) fails the step that
    was running, with a reference the journal and the provisioning log have, and never the error's message."""
    monkeypatch.setenv("SUVERYN_REFERENCES_DIR", str(tmp_path / "references"))
    fake_tools()
    answer_everything(api)
    api("POST", "provision", {})

    def unreadable(work):
        raise OSError("the disk said something about notary-ghent's files")
    monkeypatch.setattr(s, "models_media", unreadable)
    assert s.provision() == 1
    progress = json.loads((s.STATE / "progress.json").read_text())
    failed = next(st for st in progress["steps"] if st["state"] == "failed")
    assert progress["state"] == "failed" and failed["message"]["code"] == "system.internal"
    ref = failed["message"]["params"]["ref"]
    journal = capfd.readouterr().err
    assert f"internal {ref}: provisioning: OSError at " in journal and "unreadable" in journal
    log = (s.LOGS / "setup-provision.log").read_text()
    assert f"internal {ref}" in log and "notary-ghent" not in journal + log
    assert not (s.ANSWERS / "start").exists() and not s.SETUP_COMPLETE.exists()
    entry = handed_over(tmp_path / "references", ref)  # for Status (#295)
    assert (entry["part"], entry["error"]) == ("setup", "OSError") and "notary-ghent" not in json.dumps(entry)


@pytest.mark.parametrize("job", ["restore_check", "restore_run"])
def test_a_failure_nobody_planned_for_in_a_restore_ends_it_with_a_reference(s, api, monkeypatch, capfd, job, tmp_path):
    """A restore's check or run that breaks in a way nobody planned for says so with a reference, and forgets the
    recovery key, rather than spinning on "checking" or "restoring"."""
    monkeypatch.setenv("SUVERYN_REFERENCES_DIR", str(tmp_path / "references"))
    api("PUT", "answers/restore", {"target": "usb", "disk": "usb-SanDisk_Extreme_4C53", "key": KEY_FILE})
    if job == "restore_run":
        s.RESTORE.write_text(json.dumps({"state": "checked", "backup": {
            "file": "suveryn-backup_notary-ghent_20261023T023900Z.tar.zst.age", "created": "2026-10-23T02:39:00Z",
            "appliance": "notary-ghent"}, "choices": []}))
        (s.ANSWERS / "restore-check").unlink(missing_ok=True)
        (s.ANSWERS / "restore-start").touch()

    def broken(work):
        raise ValueError(f"something about {KEY}")
    monkeypatch.setattr(s, "restore_inputs", broken)
    assert s.provision() == 1
    r = json.loads(s.RESTORE.read_text())
    assert r["state"] == "failed" and r["message"]["code"] == "system.internal"
    assert all(st["state"] != "running" for st in r.get("steps", []))
    assert job != "restore_run" or [st["state"] for st in r["steps"]][0] == "failed"
    journal = capfd.readouterr().err
    assert f"internal {r['message']['params']['ref']}: " in journal and "ValueError" in journal and KEY not in journal
    entry = handed_over(tmp_path / "references", r["message"]["params"]["ref"])  # for Status, as a restore (#295)
    assert (entry["part"], entry["error"]) == ("restore", "ValueError") and KEY not in json.dumps(entry)
    assert not (s.ANSWERS / "recovery-key").exists() and not (s.ANSWERS / "restore-check").exists()
    assert not (s.ANSWERS / "restore-start").exists()  # never started again by its path unit


def test_a_restore_that_fails_before_it_starts_isnt_started_again(s, api, monkeypatch):
    """A failure before the check has taken its trigger file: the trigger goes too, so the path unit doesn't start
    the check again and the screen doesn't stay on "checking"."""
    api("PUT", "answers/restore", {"target": "usb", "disk": "usb-SanDisk_Extreme_4C53", "key": KEY_FILE})
    assert (s.ANSWERS / "restore-check").exists()
    monkeypatch.setattr(s, "restore_check", lambda: (_ for _ in ()).throw(OSError("nothing done yet")))
    assert s.provision() == 1
    assert not (s.ANSWERS / "restore-check").exists()
    assert json.loads(s.RESTORE.read_text())["message"]["code"] == "system.internal"


def test_a_failed_restore_forgets_the_shares_password_in_the_work_folder_too(s, api, monkeypatch):
    """The share's password and the settings copied for the backup tool go too, as when a restore fails as planned."""
    api("PUT", "answers/restore", {"target": "share", "protocol": "smb", "address": "\\\\nas.office.lan\\backups",
                                   "user": "backup", "password": "not-a-real-password", "key": KEY_FILE})
    copy_secrets = s.restore_inputs

    def then_broken(work):
        copy_secrets(work)
        raise OSError("after the secrets were copied")
    monkeypatch.setattr(s, "restore_inputs", then_broken)
    assert s.provision() == 1
    work = Path(os.environ["SUVERYN_SETUP_WORK"])
    assert not (work / "restore-share-password").exists() and not (work / "restore-settings.json").exists()
    assert not (s.ANSWERS / "restore-share-password").exists()


def test_a_failure_nobody_planned_for_while_closing_setup_fails_the_last_step(s, api, fake_tools, monkeypatch):
    """Provisioning was done: closing setup (the office's certificate, nginx) failing is said on the last step, never
    on the database, which worked."""
    fake_tools()
    answer_everything(api)
    (s.ANSWERS / "seen-done").touch()
    api("POST", "provision", {})
    monkeypatch.setattr(s, "finish", lambda answers, files: (_ for _ in ()).throw(OSError("nginx")))
    assert s.provision() == 1
    progress = json.loads((s.STATE / "progress.json").read_text())
    assert progress["state"] == "failed"
    assert [st["state"] for st in progress["steps"]] == ["done", "done", "done", "done", "failed"]
    assert progress["steps"][-1]["message"]["code"] == "system.internal"


def test_the_outgoing_result_follows_the_mode(s, api, fake_tools, monkeypatch):
    fake_tools()
    for network, passed, outgoing in ((("air-gapped", "approved"), True, "blocked"), (("connected", "all"), True, "not_checked"),
                                      (("connected", "approved"), False, "not_limited")):
        answer_everything(api)
        api("PUT", "answers/network", {"mode": network[0], "outgoing": network[1]})
        check = Path(s.NETWORK_MODE_TOOL)
        check.write_text(f"#!/bin/sh\necho '{{\"passed\": {str(passed).lower()}}}'\n")
        (s.ANSWERS / "seen-done").touch()
        api("POST", "provision", {})
        assert s.provision() == 0
        assert json.loads((s.STATE / "progress.json").read_text())["outgoing"] == outgoing
        s.SETUP_COMPLETE.unlink()
        (s.STATE / "progress.json").unlink()
        s.ANSWERS.mkdir()


# ---------------------------------------------------------------------------- nginx
def test_the_setup_locations_keep_the_headers_and_stay_on_the_offices_network():
    snippet = (HERE / "nginx-setup.conf").read_text()
    blocks = dict(re.findall(r"location\s+([^{]+)\{(.*?)\n\}", snippet, re.S))
    assert set(b.strip() for b in blocks) == {"= /", "/setup/v1/"}
    for body in blocks.values():
        assert "include /etc/nginx/snippets/suveryn-headers.conf;" in body
        assert "include /etc/nginx/snippets/suveryn-csp.conf;" in body
        assert body.strip().count("deny all;") == 1 and "allow 192.168.0.0/16;" in body and "allow 0.0.0.0" not in body
    assert "proxy_pass http://127.0.0.1:@PORT@;" in blocks["/setup/v1/ "]
    site = (HERE / "nginx-setup-site.conf.template").read_text()
    assert site.startswith("# sūveryn web setup site") and "include /etc/suveryn/nginx-setup*.conf;" in site
    real = (REPO / "reverse-proxy" / "suveryn.conf.template").read_text()
    assert "include /etc/suveryn/nginx-setup*.conf;" in real and re.search(r"location = /setup.html \{\s*return 404;", real)
    assert re.search(r"location /setup/ \{[^}]*\n\s*return 404;", real)


def test_prepare_writes_the_facts_and_the_setup_site(tmp_path, monkeypatch):
    mod = load(tmp_path)
    (mod.VAR / "host").mkdir(parents=True)
    (mod.VAR / "host" / "hostname").write_text("notary-ghent\n")
    (mod.VAR / "identity").mkdir()
    (mod.VAR / "identity" / "identity.json").write_text(json.dumps({"uuid": APPLIANCE, "fingerprint": "cd" * 32}))
    (mod.VAR / "installed.json").write_text(json.dumps({"language": "fr", "models": [{"name": "qwen3-30b-a3b"}]}))
    monkeypatch.setattr(mod, "network", lambda: {"address": "10.0.0.7/24", "dhcp": False, "gateway": "", "dns": ""})
    if os.geteuid() != 0:  # on an installed appliance the user exists, and only root may give it the folder (#265)
        monkeypatch.setattr(mod, "USER", "suveryn-setup-not-on-this-machine")
    calls = []
    real = mod.provision_module()  # its nginx helpers, with the TLS step standing in

    def tls(host, cert, key, ips):
        calls.append((host, cert, key, ips))
        (mod.ETC / "tls" / "server.crt").write_text("the local CA's certificate")
    monkeypatch.setattr(real, "tls", tls)
    monkeypatch.setattr(mod, "provision_module", lambda: real)
    mod.prepare()
    assert json.loads((mod.STATE / "facts.json").read_text()) == {
        "name": "notary-ghent", "language": "fr", "appliance": {"id": APPLIANCE, "fingerprint": "cd" * 32},
        "models": ["qwen3-30b-a3b"]}
    assert calls == [("notary-ghent.local", None, None, ["10.0.0.7"])]
    assert mod.SETUP_CERT.read_text() == "the local CA's certificate"
    site = (mod.NGINX / "sites-available" / "suveryn").read_text()
    assert "server_name notary-ghent.local _;" in site
    assert (mod.NGINX / "sites-enabled" / "suveryn").resolve() == (mod.NGINX / "sites-available" / "suveryn")
    assert "proxy_pass http://127.0.0.1:8090;" in mod.NGINX_SETUP.read_text()
    # The real site, once provisioning wrote it, is left alone.
    (mod.NGINX / "sites-available" / "suveryn").write_text("# the real site")
    mod.prepare()
    assert (mod.NGINX / "sites-available" / "suveryn").read_text() == "# the real site"


@pytest.mark.parametrize("site", ["test", "on-premises"])
def test_the_setup_site_adds_sites_enabled_on_a_test_site_only(site, tmp_path, monkeypatch):
    """suveryn-tracker#225: on a test site (the Pod) provision adds a missing sites-enabled/ line to nginx.conf;
    on an office's appliance it stops instead."""
    mod = load(tmp_path, SUVERYN_SETUP_SITE=site)
    monkeypatch.delenv("SUVERYN_SETUP_TEST")  # reach the nginx part
    real = mod.provision_module()
    real.NGINX = mod.NGINX
    asked = []
    monkeypatch.setattr(real, "sites_loaded", lambda marker, test_machine=False: asked.append(test_machine))
    monkeypatch.setattr(real, "start_nginx", lambda: None)
    monkeypatch.setattr(mod, "provision_module", lambda: real)
    monkeypatch.setattr(mod, "run", lambda *a, **k: (0, ""))
    mod.nginx_setup_site("notary-ghent.local")
    assert asked == [site == "test"]


@pytest.mark.parametrize("site", [None, "test"])
def test_provisioning_knows_the_site_the_setup_says(site, tmp_path, monkeypatch):
    """The setup hands its SITE to suveryn-provision, which has its own list of choices: a word that list doesn't
    have is refused before --help is shown, and every web setup would stop there."""
    monkeypatch.delenv("SUVERYN_SETUP_SITE", raising=False)  # load() leaves another test's behind
    mod = load(tmp_path, **({"SUVERYN_SETUP_SITE": site} if site else {}))  # None: the setup's own default
    r = subprocess.run([sys.executable, str(HERE.parent / "provision" / "suveryn-provision"), "first-boot",
                        "--site", mod.SITE, "--help"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_on_the_read_only_system_the_site_goes_to_the_data_partition(tmp_path, monkeypatch):
    """image/mkosi: /etc/nginx/sites-enabled/suveryn is a link into /var/lib/suveryn/nginx, built in."""
    mod = load(tmp_path)
    real = mod.provision_module()
    data = tmp_path / "var-nginx" / "suveryn"
    enabled = mod.NGINX / "sites-enabled" / "suveryn"
    enabled.parent.mkdir(parents=True)
    monkeypatch.setattr(real.os, "readlink", lambda p: "/var/lib/suveryn/nginx/suveryn" if Path(p) == enabled else os.readlink(p))
    enabled.symlink_to(data)
    real.NGINX = mod.NGINX
    monkeypatch.setattr(real, "Path", lambda p: data if p == "/var/lib/suveryn/nginx/suveryn" else Path(p))
    assert real.site_file() == data and data.parent.is_dir()


def test_serve_refuses_to_run_as_root(tmp_path):
    if os.geteuid() != 0:
        pytest.skip("needs root to see the refusal")
    r = subprocess.run([sys.executable, HERE / "suveryn-setup", "serve"], capture_output=True, text=True,
                       env={"PATH": os.environ["PATH"], "SUVERYN_SETUP_DIR": str(tmp_path),
                            "SUVERYN_CORE_MESSAGES": str(CORE_MESSAGES)})
    assert r.returncode != 0 and "not as root" in r.stderr


# ---------------------------------------------------------------------------- restoring a backup (#56)
# A throwaway age identity (age-keygen), in the file setup's browser makes. Not used anywhere.
KEY = "AGE-SECRET-KEY-1QYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQSZQGPQYQSUHVQ6Q"
KEY_FILE = f"# created: 2026-10-24T09:00:00Z\n# public key: {RECIPIENT}\n{KEY}\n"


def test_where_the_backups_are_and_the_key_are_checked(s):
    disks = [{"id": "usb-SanDisk_Extreme_4C53"}]
    answer, key, password = s.check_restore({"target": "usb", "disk": "usb-SanDisk_Extreme_4C53", "key": KEY_FILE}, disks)
    assert answer == {"target": "usb", "disk": "usb-SanDisk_Extreme_4C53"} and key == KEY and password is None
    answer, key, password = s.check_restore({"target": "share", "protocol": "smb", "address": "\\\\nas\\backups",
                                             "user": "bk", "password": "pw", "key": KEY}, disks)
    assert answer["protocol"] == "smb" and "key" not in answer and password == "pw"
    for bad, code in (({"target": "usb", "disk": "usb-SanDisk_Extreme_4C53", "key": "AGE-SECRET-KEY-1short"}, {"key": "backup.not_a_key"}),
                      ({"target": "usb", "disk": "usb-Gone", "key": KEY}, {"disk": "backup.disk_gone"}),
                      ({"target": "share", "protocol": "smb", "address": "nas", "key": KEY}, {"address": "backup.share_address_invalid"}),
                      ({"target": "later", "key": KEY}, {"_": "request.invalid"})):
        with pytest.raises(s.Refused) as e:
            s.check_restore(bad, disks)
        assert said(e) == code


def stand_in(path: Path, text: str) -> Path:
    path.write_text("#!/usr/bin/env python3\n" + text)
    path.chmod(0o755)
    return path


def test_a_backup_is_found_checked_restored_and_setup_closes(s, api, tmp_path):
    seen = tmp_path / "seen.json"
    s.BACKUP_TOOL = stand_in(tmp_path / "backup-tool", f"""import json, sys
args = sys.argv[1:]
settings = json.load(open(args[args.index("--settings") + 1]))
key = open(args[args.index("--identity") + 1]).read().strip()
json.dump({{"settings": settings, "key_ok": key == {KEY!r}}}, open({str(seen)!r}, "w"))
if args[args.index("--share-secret") + 2 if "--share-secret" in args else 2] == "find":
    print(json.dumps({{"found": True, "backups": [
        {{"file": "suveryn-backup_notary-ghent_20261023T023900Z.tar.zst.age", "at": "2026-10-23T02:39:00Z", "size": 1200,
         "appliance": "notary-ghent"}},
        {{"file": "suveryn-backup_notary-ghent_20261016T023900Z.tar.zst.age", "at": "2026-10-16T02:39:00Z", "size": 1100,
         "appliance": "notary-ghent"}}]}}))
else:
    assert args[args.index("check") + 1] == "suveryn-backup_notary-ghent_20261023T023900Z.tar.zst.age"  # the newest of the key's, checked
    print(json.dumps({{"usable": True, "file": "suveryn-backup_notary-ghent_20261023T023900Z.tar.zst.age",
                      "created": "2026-10-23T02:39:00Z", "appliance": "notary-ghent", "entries": {{}}, "files": ["etc"]}}))
""")
    s.PROVISION = stand_in(tmp_path / "provision", """import sys
assert sys.argv[1] == "restore" and sys.argv[sys.argv.index("--backup") + 1] == "suveryn-backup_notary-ghent_20261016T023900Z.tar.zst.age"
for t in ("PostgreSQL 16 + pgvector", "Restoring the backup", "Model files (x)", "Network mode", "Starting the services", "Verify"):
    print("== " + t, flush=True)
""")
    status, body = api("PUT", "answers/restore", {"target": "usb", "disk": "usb-SanDisk_Extreme_4C53", "key": KEY_FILE})
    assert status == 202 and body == {"state": "checking"}
    assert stat.S_IMODE((s.ANSWERS / "recovery-key").stat().st_mode) == 0o600
    _, state = api("GET", "state")
    assert state["restore"] == {"state": "checking"} and KEY not in json.dumps(state)
    assert s.restore_check() == 0
    assert json.loads(seen.read_text()) == {"settings": {"target": "usb", "disk": "usb-SanDisk_Extreme_4C53"}, "key_ok": True}
    _, r = api("GET", "restore")
    assert r["state"] == "checked" and r["backup"] == {"file": "suveryn-backup_notary-ghent_20261023T023900Z.tar.zst.age",
                                                       "created": "2026-10-23T02:39:00Z", "appliance": "notary-ghent"}
    assert [c["created"] for c in r["choices"]] == ["2026-10-23T02:39:00Z", "2026-10-16T02:39:00Z"]
    assert api("PUT", "answers/network", {"mode": "connected", "outgoing": "approved"}) == (204, None)  # still open until it starts
    # only one of the backups the check found for this key, never another appliance's
    assert api("POST", "restore/start", {"file": "suveryn-backup_other_20261024T023900Z.tar.zst.age"})[0] == 422
    status, r = api("POST", "restore/start", {"file": "suveryn-backup_notary-ghent_20261016T023900Z.tar.zst.age"})  # a week earlier
    assert status == 200 and r["state"] == "restoring" and r["backup"]["created"] == "2026-10-16T02:39:00Z"
    assert api("PUT", "answers/network", {"mode": "connected", "outgoing": "approved"}) == refused("setup.restore_started", 409)
    assert s.restore_run() == 0
    done = json.loads(s.RESTORE.read_text())
    assert done["state"] == "done" and done["address"] == "https://notary-ghent.local"
    assert [st["state"] for st in done["steps"]] == ["done"] * 5
    assert s.SETUP_COMPLETE.exists() and not s.ANSWERS.exists()  # the key and the answers gone with setup


def restore_started(s, api, tmp_path, fail_after: str | None = None) -> Path:
    """A restore checked and started, whose stand-in suveryn-provision does at its restore step what the real one does
    to the setup (the backup's settings folder in place of the setup's: its setup-complete, no setup locations) and,
    at each later step, notes whether the setup's API is back. With ``fail_after``, it fails after that step."""
    notes = tmp_path / "api-back.txt"
    s.BACKUP_TOOL = stand_in(tmp_path / "backup-tool", f"""import json, sys
args = sys.argv[1:]
backup = {{"file": "suveryn-backup_notary-ghent_20261023T023900Z.tar.zst.age", "at": "2026-10-23T02:39:00Z", "size": 1,
          "appliance": "notary-ghent"}}
if "find" in args:
    print(json.dumps({{"found": True, "backups": [backup]}}))
else:
    print(json.dumps({{"usable": True, "file": backup["file"], "created": backup["at"], "appliance": "notary-ghent"}}))
""")
    s.PROVISION = stand_in(tmp_path / "provision", f"""import os, sys
from pathlib import Path
etc = Path({str(s.ETC)!r})
for t in ("PostgreSQL 16 + pgvector", "Restoring the backup", "Model files (x)", "Network mode", "Starting the services", "Verify"):
    print("== " + t, flush=True)
    if t == "Restoring the backup":
        (etc / "nginx-setup.conf").unlink(missing_ok=True)
        (etc / "setup-complete").write_text("2026-10-01T09:00:00Z\\n")
    else:
        import time; time.sleep(0.3)  # the setup service reads the line before this note
        open({str(notes)!r}, "a").write(t + " " + str((etc / "nginx-setup-api.conf").exists()) + "\\n")
    if {fail_after!r} and t.startswith({fail_after!r} or "-"):
        sys.exit(1)
""")
    s.write_file(s.NGINX_SETUP, "location = / {}\n")  # as prepare left it
    assert api("PUT", "answers/restore", {"target": "usb", "disk": "usb-SanDisk_Extreme_4C53", "key": KEY_FILE})[0] == 202
    assert s.restore_check() == 0
    assert api("POST", "restore/start", {"file": "suveryn-backup_notary-ghent_20261023T023900Z.tar.zst.age"})[0] == 200
    return notes


def test_after_the_restore_step_the_setup_api_alone_comes_back_and_goes_when_setup_closes(s, api, tmp_path):
    notes = restore_started(s, api, tmp_path)
    assert s.restore_run() == 0
    # the page's API from the step after the restore step on, the setup page itself never (#366)
    assert notes.read_text().splitlines() == ["PostgreSQL 16 + pgvector False", "Model files (x) True", "Network mode True",
                                              "Starting the services True", "Verify True"]
    api_file = s.setup_api_locations()  # the page at /setup and the API, never at / (the backup's chat stays there)
    assert "location = /setup {" in api_file and "location /setup/v1/ {" in api_file and "location = / {" not in api_file
    assert api_file.count("deny all;") == 2
    assert not s.NGINX_SETUP_API.exists() and not s.NGINX_SETUP.exists() and not s.ANSWERS.exists()


def test_setup_closes_once_the_page_has_the_end_or_after_the_wait(s, api, tmp_path, monkeypatch):
    import threading
    restore_started(s, api, tmp_path)
    monkeypatch.setattr(s, "RESTORE_SEEN_WAIT", 30)
    t = threading.Thread(target=s.restore_run)
    t.start()
    for _ in range(100):
        if (json.loads(s.RESTORE.read_text()) if s.RESTORE.exists() else {}).get("state") == "done":
            break
        time.sleep(0.1)
    time.sleep(1.5)
    assert t.is_alive() and s.ANSWERS.exists() and s.NGINX_SETUP_API.exists()  # waiting for the page
    assert api("GET", "restore")[1]["state"] == "done"
    t.join(5)
    assert not t.is_alive() and not s.ANSWERS.exists() and not s.NGINX_SETUP_API.exists()


def test_a_failure_after_the_backups_settings_came_in_stays_to_be_seen_and_the_setup_takes_no_answers(s, api, tmp_path):
    restore_started(s, api, tmp_path, fail_after="Network mode")
    assert s.restore_run() == 1
    r = json.loads(s.RESTORE.read_text())
    assert r["state"] == "failed" and [st["state"] for st in r["steps"]][:3] == ["done", "done", "done"] and s.settings_in()
    assert s.NGINX_SETUP_API.exists() and not s.NGINX_SETUP.exists()  # the failure shows at /setup, at the old address too
    assert not (s.ANSWERS / "recovery-key").exists()
    # the office's settings are on this appliance now: no new restore, no other answer
    assert api("PUT", "answers/restore", {"target": "usb", "disk": "usb-SanDisk_Extreme_4C53", "key": KEY_FILE}) \
        == refused("setup.restore_started", 409)
    assert api("PUT", "answers/network", {"mode": "connected", "outgoing": "approved"}) == refused("setup.restore_started", 409)


def test_a_failure_in_the_restore_step_can_be_tried_again(s, api, tmp_path):
    # suveryn-provision stopped before its next step: the restore step failed, and the screen offers Try again; the setup
    # decides by the same fact (the restore step done or not), so it takes the answers again (suveryn-provision restore
    # is safe to repeat)
    restore_started(s, api, tmp_path, fail_after="Restoring the backup")
    assert s.restore_run() == 1
    assert json.loads(s.RESTORE.read_text())["steps"][1]["state"] == "failed" and not s.settings_in()
    assert api("PUT", "answers/restore", {"target": "usb", "disk": "usb-SanDisk_Extreme_4C53", "key": KEY_FILE})[0] == 202


def damaged_target(s, api, tmp_path, days: list[str], unreadable: list[str], checks: dict[str, str]) -> Path:
    """A stand-in backup tool: ``find`` gives the backups of ``days`` the key opens and those of ``unreadable``
    age can't read; ``check`` answers each day with ``checks`` (``usable`` or a code). The days checked are
    written to the file it returns, in order."""
    tried = tmp_path / "tried.txt"
    name = "suveryn-backup_notary-ghent_202610{}T023900Z.tar.zst.age"
    entry = lambda d: {"file": name.format(d), "at": f"2026-10-{d}T02:39:00Z", "size": 1, "appliance": "notary-ghent"}  # noqa: E731
    s.BACKUP_TOOL = stand_in(tmp_path / "backup-tool", f"""import json, sys
args = sys.argv[1:]
if args[2] == "find":
    print(json.dumps({{"found": True, "backups": {[entry(d) for d in days]!r}, "damaged": {[entry(d) for d in unreadable]!r}}}))
else:
    day = args[args.index("check") + 1][len("suveryn-backup_notary-ghent_202610"):][:2]
    open({str(tried)!r}, "a").write(day + "\\n")
    said = {checks!r}[day]
    print(json.dumps({{"usable": True, "file": args[args.index("check") + 1], "created": f"2026-10-{{day}}T02:39:00Z",
                      "appliance": "notary-ghent"}} if said == "usable" else {{"usable": False, "failure": {{"code": said, "params": {{}}}}}}))
""")
    assert api("PUT", "answers/restore", {"target": "usb", "disk": "usb-SanDisk_Extreme_4C53", "key": KEY})[0] == 202
    return tried


def test_a_damaged_newest_backup_is_said_and_the_newest_whole_one_is_offered(s, api, tmp_path):
    """suveryn-tracker#166: the newest backup used to be left out without a word when age couldn't read it, and
    the whole restore stopped when its check found it damaged further in. The founder's choice: check older
    ones, up to three, and say the newest is damaged."""
    # the newest (23rd) unreadable by age, the next (22nd) damaged further in: the 21st is offered
    tried = damaged_target(s, api, tmp_path, ["22", "21", "16"], ["23"], {"22": "backup.damaged", "21": "usable", "16": "usable"})
    assert s.restore_check() == 0
    r = api("GET", "restore")[1]
    assert tried.read_text().split() == ["22", "21"]
    assert r["state"] == "checked" and r["backup"]["created"] == "2026-10-21T02:39:00Z"
    assert r["warning"] == {"kind": "warning", "code": "backup.newest_damaged", "params": {"newest": "2026-10-23T02:39:00Z",
                                                                                         "whole": "2026-10-21T02:39:00Z"}}
    assert [c["created"] for c in r["choices"]] == ["2026-10-21T02:39:00Z", "2026-10-16T02:39:00Z"]  # the damaged ones not offered
    # nothing damaged: no warning
    tried.unlink()
    tried = damaged_target(s, api, tmp_path, ["23", "16"], ["01"], {"23": "usable", "16": "usable"})
    assert s.restore_check() == 0
    r = api("GET", "restore")[1]
    assert tried.read_text().split() == ["23"] and "warning" not in r and r["backup"]["created"] == "2026-10-23T02:39:00Z"


def test_when_the_newest_backups_are_all_damaged_the_check_stops_after_three_older_ones(s, api, tmp_path):
    tried = damaged_target(s, api, tmp_path, ["23", "22", "21", "20", "19"], [], {d: "backup.damaged" for d in ("23", "22", "21", "20")} | {"19": "usable"})
    assert s.restore_check() == 1
    assert tried.read_text().split() == ["23", "22", "21", "20"]  # the newest and three older ones, no more
    assert api("GET", "restore")[1] == {"state": "failed", "message": {"kind": "refused", "code": "backup.damaged", "params": {
        "newest": "2026-10-23T02:39:00Z", "oldest": "2026-10-20T02:39:00Z"}}}  # the screen says from when to when


def test_a_check_that_fails_for_another_reason_doesnt_try_older_backups(s, api, tmp_path):
    # too large (#164) stops too: an older backup would quietly lose recent work, and is usually as large (the founder)
    for code in ("backup.version_too_new", "backup.too_large"):
        (tmp_path / code).mkdir()
        tried = damaged_target(s, api, tmp_path / code, ["23", "16"], [], {"23": code, "16": "usable"})
        assert s.restore_check() == 1
        assert tried.read_text().split() == ["23"]
        assert api("GET", "restore")[1]["message"]["code"] == code


def test_a_restore_check_that_fails_says_why_and_the_restore_cant_start(s, api, tmp_path):
    # the backup tool says why as a code of the registry, and the setup passes it on as it is (suveryn-tracker#154)
    for code in ("backup.not_a_key", "backup.key_mismatch", "backup.not_found", "backup.target_unreachable", "backup.share_login_refused",
                 "backup.file_system_unsupported", "backup.damaged", "backup.too_large", "backup.version_too_new"):
        said = {"code": code, "params": {}}
        s.BACKUP_TOOL = stand_in(tmp_path / f"tool-{code}", f"import json; print(json.dumps({{'usable': False, 'failure': {said!r}}})); raise SystemExit(1)\n")
        assert api("PUT", "answers/restore", {"target": "usb", "disk": "usb-SanDisk_Extreme_4C53", "key": KEY})[0] == 202
        assert s.restore_check() == 1
        assert api("GET", "restore")[1] == {"state": "failed", "message": {
            "kind": "unavailable" if code == "backup.target_unreachable" else "refused", "code": code, "params": {}}}
        assert not (s.ANSWERS / "recovery-key").exists()  # asked for again, not kept
    assert api("POST", "restore/start") == refused("setup.backup_not_checked", 409)


def test_a_failed_verify_names_the_check_that_failed_not_the_last_line(s, api, fake_tools):
    """VM regression of 29 October, finding 8: the screen showed provisioning's last line ("Outgoing traffic: not
    checked"), not what failed."""
    fake_tools(fail_at="Verify")
    answer_everything(api)
    api("POST", "provision", {})
    assert s.provision() == 1
    p = api("GET", "provision")[1]
    errors = [st.get("detail") for st in p["steps"] if st["state"] == "failed"]
    assert errors == ["Reader sandbox: the test PDF wasn't read"]
