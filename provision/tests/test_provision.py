"""suveryn-provision's decisions that need no machine: the GPU licence and memory checks, environment and unit
files, llama-server presets, and the test PDF. The installation itself is checked by
``suveryn-provision verify`` on the machine (provision/README.md). Any machine:

    python3 -m pytest provision/tests
"""

import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent
loader = importlib.machinery.SourceFileLoader("provision", str(HERE / "suveryn-provision"))
spec = importlib.util.spec_from_loader("provision", loader)
p = importlib.util.module_from_spec(spec)
loader.exec_module(p)

# suveryn-core at the pinned commit (CI: SUVERYN_CORE): llama-server's presets are written with its models/scripts/presets.py.
CORE = Path(os.environ.get("SUVERYN_CORE", HERE.parents[1] / "suveryn-core"))
with_core = pytest.mark.skipif(not (CORE / "models" / "scripts" / "presets.py").exists(),
                               reason=f"no suveryn-core with models/scripts/presets.py at {CORE} (set SUVERYN_CORE)")


@pytest.mark.parametrize(("site", "may", "says"), [
    ("on-premises", True, "on-premises office installation"),
    ("test", True, "TEST or development machine"),
    ("datacenter", False, "forbids datacenter deployment"),
    (None, False, "Say where this machine runs"),
])
def test_a_geforce_card_needs_the_site_said_and_never_runs_in_a_datacenter(site, may, says):
    ok, message = p.gpu_verdict(["NVIDIA GeForce RTX 5090"], site)
    assert ok is may and says in message


def test_a_datacenter_card_has_no_site_restriction_and_no_gpu_stops():
    assert p.gpu_verdict(["NVIDIA RTX 6000 Ada Generation"], None)[0] is True
    assert p.gpu_verdict(["NVIDIA L40S"], "datacenter")[0] is True
    assert p.gpu_verdict([], "on-premises") == (False, "no NVIDIA GPU found (nvidia-smi); llama-server and Docling need one")


QWEN = {"models": [{"id": "qwen4-35b-a3b", "name": "Qwen4 35B-A3B", "role": "llm", "default": True, "gpu_memory_mib": 26624},
                   {"id": "mistral-small-3.2-24b", "name": "Mistral Small 3.2", "role": "llm", "gpu_memory_mib": 23552},
                   {"id": "bge-m3", "role": "embedding"}]}


@pytest.mark.parametrize(("cards", "may", "says"), [
    ([("NVIDIA GeForce RTX 5090", 32607)], True, "NVIDIA GeForce RTX 5090 has 32,607 MiB (32 GiB); Qwen4 35B-A3B, the default model, needs 26,624 MiB (26 GiB)"),
    ([("NVIDIA RTX 6000 Ada Generation", 49140)], True, "has 49,140 MiB"),
    ([("NVIDIA GeForce RTX 4090", 24564)], False, "NVIDIA GeForce RTX 4090 has 24,564 MiB (24 GiB). Qwen4 35B-A3B, the default model, needs 26,624 MiB (26 GiB) on one card"),
    ([("NVIDIA GeForce RTX 4090", 24564), ("NVIDIA GeForce RTX 4090", 24564)], False, "needs 26,624 MiB (26 GiB) on one card"),
    ([("NVIDIA GeForce RTX 4090", 24564), ("NVIDIA GeForce RTX 5090", 32607)], True, "NVIDIA GeForce RTX 5090 has 32,607 MiB"),
    ([("NVIDIA GeForce RTX 5090", None)], False, "nvidia-smi says no memory for NVIDIA GeForce RTX 5090"),
])
def test_the_card_must_hold_the_default_model_the_manifest_gives(cards, may, says):
    """suveryn-tracker#339: a card smaller than the default model needs (suveryn-core's models/manifest.json) stops the
    installation, naming the card, its memory and the need; several cards count by the largest, as the model and the
    reader were measured on one."""
    model, need = p.default_model_memory(QWEN)
    assert (model, need) == ("Qwen4 35B-A3B", 26624)
    ok, message = p.gpu_memory_verdict(cards, model, need)
    assert ok is may and says in message, message


def test_a_core_whose_manifest_gives_no_gpu_memory_is_said_not_checked():
    """A pinned suveryn-core from before suveryn-tracker#339 gives no number: the check says so, and doesn't stop."""
    old = {"models": [{"id": "qwen3.8-27b", "role": "llm", "default": True}]}
    model, need = p.default_model_memory(old)
    assert (model, need) == ("qwen3.8-27b", None)
    ok, message = p.gpu_memory_verdict([("NVIDIA GeForce RTX 4090", 24564)], model, need)
    assert ok and "not checked" in message


def test_the_cards_and_their_memory_are_read_from_nvidia_smi(monkeypatch):
    out = "NVIDIA GeForce RTX 4090, 24564\nNVIDIA RTX 6000 Ada Generation, 49140\nNVIDIA Odd, [N/A]\n"
    monkeypatch.setattr(p.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, out, ""))
    assert p.gpu_cards() == [("NVIDIA GeForce RTX 4090", 24564), ("NVIDIA RTX 6000 Ada Generation", 49140), ("NVIDIA Odd", None)]
    assert p.gpu_names() == ["NVIDIA GeForce RTX 4090", "NVIDIA RTX 6000 Ada Generation", "NVIDIA Odd"]


def test_environment_files_round_trip_and_refuse_injection(tmp_path, monkeypatch):
    monkeypatch.setattr(p.pwd, "getpwnam", lambda name: type("pw", (), {"pw_uid": -1, "pw_gid": -1}))
    monkeypatch.setattr(p.os, "chown", lambda *a: None)
    path = tmp_path / "gateway.env"
    p.write_env(path, {"SUVERYN_DATABASE_URL": "postgresql://suveryn:pw@127.0.0.1:5432/suveryn"}, "suveryn", header="# x\n")
    assert p.read_env(path) == {"SUVERYN_DATABASE_URL": "postgresql://suveryn:pw@127.0.0.1:5432/suveryn"}
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(SystemExit):
        p.write_env(path, {"A": "x\nSUVERYN_EXTRACT_UNSANDBOXED=on"}, "suveryn")  # a value can't add a line
    assert "SUVERYN_EXTRACT_UNSANDBOXED" not in path.read_text()


def test_first_boot_settings_for_cases_are_checked(tmp_path):
    env = tmp_path / "first-boot.env"
    env.write_text("PUBLIC_URL=https://suveryn.office.example\nCASES_ACCESS=office\nCASES_KEEP=1y\n")
    assert p.first_boot_config(env) == {"PUBLIC_URL": "https://suveryn.office.example", "CASES_ACCESS": "office", "CASES_KEEP": "1y"}
    for bad in ("CASES_ACCESS=everyone", "CASES_KEEP=2y", "CASES_PERIOD=1y", "CONVERSATIONS_KEEP=forever"):
        env.write_text(f"PUBLIC_URL=https://suveryn.office.example\n{bad}\n")
        with pytest.raises(SystemExit):
            p.first_boot_config(env)


def test_the_test_runner_reads_the_same_units_systemd_does():
    unit = p.parse_unit(HERE / "systemd" / "suveryn-gateway.service")
    assert unit["User"] == "suveryn"
    assert unit["env_files"] == [(False, Path("/etc/suveryn/gateway.env")), (True, Path("/etc/suveryn/network-mode.env"))]
    assert unit["ExecStart"] == "/opt/suveryn/core/.venv/bin/suveryn-gateway"
    for name in p.UNITS:
        u = p.parse_unit(HERE / "systemd" / f"{name}.service")
        assert u.get("User") and u.get("ExecStart")


@with_core
def test_presets_come_from_the_manifest(monkeypatch):
    """suveryn-tracker#189: each model's options are the manifest's, written by core's script, not settings of our own."""
    monkeypatch.setattr(p, "CORE", CORE)
    llms = [{"id": "qwen3.8-27b", "file": "Q.gguf", "default": True,
             "llama_server_args": "-ngl 99 -ctk q8_0 --jinja --chat-template-kwargs '{\"enable_thinking\":false}'"},
            {"id": "mistral-small-3.2-24b", "file": "M.gguf", "llama_server_args": "-ngl 99 -ctk q4_0 -ctv q4_0"}]
    ini = p.presets(llms)
    qwen, mistral = ini.split("[qwen3.8-27b]")[1].split("[mistral-small-3.2-24b]")
    assert f"model = {p.MODELS / 'Q.gguf'}" in qwen and "jinja = true" in qwen and "load-on-startup = true" in qwen
    assert 'chat-template-kwargs = {"enable_thinking":false}' in qwen and "ctk = q8_0" in qwen
    assert "ctk = q4_0" in mistral and "ctv = q4_0" in mistral
    assert "jinja" not in mistral and "load-on-startup" not in mistral
    assert "[*]" not in ini  # no shared settings of the appliance's own


@with_core
def test_the_pinned_manifest_gives_mistral_its_8_bit_cache_and_the_default_model_its_gpu_memory(monkeypatch):
    """With the manifest of the core the appliance pins: Mistral's cache is 8-bit, as the 32 GB minimum allows
    (suveryn-tracker#348), and the default model says the GPU memory it needs, so the memory check checks
    (suveryn-tracker#339)."""
    import configparser

    monkeypatch.setattr(p, "CORE", CORE)
    llms = [m for m in json.loads((CORE / "models" / "manifest.json").read_text())["models"] if m["role"] == "llm"]
    ini = configparser.ConfigParser(interpolation=None)
    ini.read_string(p.presets(llms))
    assert ini["mistral-small-3.2-24b"]["ctk"] == ini["mistral-small-3.2-24b"]["ctv"] == "q8_0"
    model, need = p.default_model_memory(json.loads((CORE / "models" / "manifest.json").read_text()))
    assert need is not None and need > 24564, model  # said, and more than a 24 GB card has


def test_the_test_pdf_is_a_valid_one_page_pdf(tmp_path):
    pdf = p.test_pdf()
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    xref = int(pdf.rsplit(b"startxref\n", 1)[1].split(b"\n")[0])
    assert pdf[xref:xref + 4] == b"xref"
    offsets = [int(line[:10]) for line in pdf[xref:].split(b"\n")[3:8]]
    for i, offset in enumerate(offsets, 1):
        assert pdf[offset:].startswith(b"%d 0 obj" % i)
    pdfium = pytest.importorskip("pypdfium2")  # where available, read it back
    path = tmp_path / "t.pdf"
    path.write_bytes(pdf)
    doc = pdfium.PdfDocument(str(path))
    assert len(doc) == 1 and "Koopprijs" in doc[0].get_textpage().get_text_range()


def test_pins_are_complete():
    v = json.loads((HERE / "versions.json").read_text())
    assert len(v["keycloak"]["sha256"]) == 64 and len(v["uv"]["sha256"]) == 64
    assert len(v["llama_cpp"]["commit"]) == 40 and len(v["suveryn_core"]["commit"]) == 40


def test_it_refuses_to_run_as_another_user():
    if sys.platform != "linux" or __import__("os").geteuid() == 0:
        pytest.skip("checks the refusal as a normal user")
    r = subprocess.run([sys.executable, str(HERE / "suveryn-provision"), "verify"], capture_output=True, text=True, check=False)
    assert r.returncode == 1 and "run as root" in r.stderr


def test_the_reader_gets_its_variables_through_env_keep_not_preserve_env():
    """sudo refuses --preserve-env without SETENV (found on the test pod: the reader didn't start), and
    SETENV would let the gateway pass the reader any variable. env_keep names exactly what it needs."""
    assert "--preserve-env" not in p.READER_WRAPPER and "SETENV" not in p.READER_WRAPPER
    needed = {"HF_HOME", "SUVERYN_EXTRACT_WORK_DIR", "SUVERYN_OCR_JOBS"}  # suveryn-core's child_env keeps these
    assert needed <= set(p.READER_ENV.split())
    # #293: core checks for itself that the reader has no network (suveryn-tracker#297): no setting says so
    assert "SUVERYN_READER_OFFLINE" not in p.READER_ENV.split() and "SUVERYN_READER_OFFLINE" not in p.READER_SETTINGS
    assert {"libreoffice-writer-nogui", "libreoffice-impress-nogui"} <= set(p.RUNTIME_PACKAGES)
    # suveryn-tracker#442: without the first no Word file is read, without the second none with a comment; Writer's
    # package only recommends them, and the image installs nothing that is only recommended
    assert {"python3-uno", "libreoffice-uiconfig-writer"} <= set(p.RUNTIME_PACKAGES)


def test_the_calculator_runs_in_the_sandbox_as_a_user_of_its_own():
    """suveryn-tracker#440: its user and folder are in the command, as sudo keeps nothing of the environment for it."""
    assert "libreoffice-calc-nogui" in p.RUNTIME_PACKAGES
    assert p.CALCULATOR_WRAPPER.startswith("sudo -n -u suveryn-calculator ") and "--user suveryn-calculator" in p.CALCULATOR_WRAPPER
    assert f"--work {p.CALCULATOR_WORK}" in p.CALCULATOR_WRAPPER and str(p.CALCULATOR_WORK) != p.READER_SETTINGS["SUVERYN_EXTRACT_WORK_DIR"]
    assert "suveryn ALL=(suveryn-calculator) NOPASSWD: /opt/suveryn/bin/suveryn-reader-sandbox *\n" in p.reader_sudoers()
    assert "Defaults>suveryn-calculator" not in p.reader_sudoers()


@pytest.mark.parametrize("said, wrapper, passed", [("49500\n", True, True), ("49500\n", False, False), ("", True, False), ("4950\n", True, False)])
def test_verify_makes_a_calculation_and_fails_when_it_cant(monkeypatch, said, wrapper, passed):
    seen = {}

    def run(command, **how):
        seen.update(how, command=command)
        return subprocess.CompletedProcess(command, 0, stdout=said, stderr="NoCalculator: LibreOffice isn't installed here")

    monkeypatch.setattr(p.subprocess, "run", run)
    ok, detail = p.verify_calculator({"SUVERYN_CALCULATOR_WRAPPER": p.CALCULATOR_WRAPPER} if wrapper else {})
    assert ok is passed and (said.strip() or "isn't installed") in detail
    assert seen["command"][:3] == [p.RUNUSER, "-u", "suveryn"] and "spreadsheet" in seen["command"][-1]  # the gateway's user, core's own code


def test_a_failure_shows_the_lines_that_name_what_failed():
    """apt's last 600 characters left out which package's set-up failed (found in an image build)."""
    out = "\n".join(["Setting up foo (1.0) ..."] * 200 + ["dpkg: error processing package postgresql-16 (--configure):",
                     " installed post-installation script subprocess returned error exit status 1",
                     "Errors were encountered while processing:", " postgresql-16"] + ["noise"] * 50)
    shown = p.error_lines(out)
    assert "dpkg: error processing package postgresql-16" in shown and "Errors were encountered" in shown
    assert p.error_lines("all fine, nothing to see") == "all fine, nothing to see"


def test_the_sandbox_boundary_check_flags_every_way_out():
    held = {"uid": 997, "euid": 997, "inet_socket": "EPERM", "inet6_socket": "EPERM", "netlink_socket": "EPERM",
            "read_secret": "EACCES", "ptrace": "EPERM", "setuid_root": "EPERM", "write_root": "EACCES",
            "unshare": "EPERM", "read_others": "EACCES", "write_others": "EACCES", "no_new_privs": "1", "seccomp": "2", "core_limit": 0}
    assert p.sandbox_boundary(held, 997) == []
    leaks = {**held, "uid": 0, "inet_socket": "allowed", "read_secret": "allowed", "write_others": "allowed", "seccomp": "0"}
    found = " ".join(p.sandbox_boundary(leaks, 997))
    assert "not suveryn-calculator" in " ".join(p.sandbox_boundary(leaks, 997, "suveryn-calculator"))
    assert "writes in the other user's folder" in found
    assert "uid 0" in found and "inet_socket" in found and "secrets" in found and "seccomp 0" in found


def test_verify_says_so_when_the_calculator_or_its_sandbox_fails(monkeypatch, capsys):
    """verify() itself, everything around it standing in: each failure is a line of its own and fails the whole."""
    checks = {"verify_calculator": True, "Sandbox boundary": True, "Calculator boundary": True}
    monkeypatch.setattr(p, "read_env", lambda path: {})
    monkeypatch.setattr(p, "wait_for", lambda *a, **k: None)
    monkeypatch.setattr(p, "http", lambda *a, **k: (200, b"{}"))
    monkeypatch.setattr(p.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "" if k.get("text") else b"", "" if k.get("text") else b""))
    for name in ("keycloak_admin", "directory_auth"):
        monkeypatch.setattr(p, name, lambda *a: None)
    monkeypatch.setattr(p, "verify_directory", lambda gw: (True, ""))
    monkeypatch.setattr(p, "verify_proxy", lambda *a: [])
    monkeypatch.setattr(p, "gateway_settings", lambda gw: {**gw, "FROM_THE_UNIT": "yes"})
    monkeypatch.setattr(p, "verify_calculator", lambda gw: (checks["verify_calculator"] and gw["FROM_THE_UNIT"] == "yes", "a sum"))
    monkeypatch.setattr(p, "_boundary", lambda name, *a: (name, checks[name], "a probe"))
    for name, line in (("verify_calculator", "FAIL Calculator: "), ("Sandbox boundary", "FAIL Sandbox boundary: "), ("Calculator boundary", "FAIL Calculator boundary: ")):
        checks.update(dict.fromkeys(checks, True))
        assert line not in (p.verify("https://office.example"), capsys.readouterr().out)[1]
        checks[name] = False
        assert p.verify("https://office.example") is False and line in capsys.readouterr().out


def test_the_gateway_gets_the_calculators_sandbox_from_its_unit_whatever_backup_was_restored(monkeypatch):
    """A gateway.env from before the calculator (a restored backup's) has no line for it: LibreOffice would run as the
    gateway itself. The unit has it, as systemd, the test runner and verify read it."""
    unit = p.parse_unit(HERE / "systemd" / "suveryn-gateway.service")
    assert unit["env"]["SUVERYN_CALCULATOR_WRAPPER"] == p.CALCULATOR_WRAPPER and "SUVERYN_CALCULATOR_WRAPPER" not in p.READER_SETTINGS
    monkeypatch.setattr(p.Path, "exists", lambda path: str(path) == "/usr/lib/systemd/system/suveryn-gateway.service")  # the read-only system's
    monkeypatch.setattr(p, "parse_unit", lambda path: unit)
    gw = p.gateway_settings({"SUVERYN_HOST": "127.0.0.1", "SUVERYN_REFERENCES_DIR": "/elsewhere"})
    assert gw["SUVERYN_CALCULATOR_WRAPPER"] == p.CALCULATOR_WRAPPER and gw["SUVERYN_REFERENCES_DIR"] == "/elsewhere"  # the file's wins


def test_a_server_started_without_systemd_never_holds_a_pipe(tmp_path):
    """#37 6b on the Pod: nginx, started directly, kept the error output pipe it was given open, and
    whoever started it waited for that pipe to close, forever. A stand-in that does the same: it
    leaves a child in the background holding everything it was given."""
    import time
    daemon = tmp_path / "fake-daemon"
    daemon.write_text("#!/bin/sh\necho starting >&2\n(sleep 30 &)\nexit 0\n")
    daemon.chmod(0o755)
    start = time.time()
    p.start_daemon([str(daemon)], "the stand-in")
    assert time.time() - start < 10
    failing = tmp_path / "failing-daemon"
    failing.write_text("#!/bin/sh\necho 'bind() to 0.0.0.0:443 failed' >&2\nexit 1\n")
    failing.chmod(0o755)
    with pytest.raises(SystemExit):
        p.start_daemon([str(failing)], "the stand-in")


@pytest.mark.parametrize("read, passed", [
    ({"status": "ready", "word": {"status": "ready", "pages": 0, "error": None, "warnings": []}}, True),
    ({"status": "ready", "word": {"status": "failed", "pages": 0, "error": "document.converter_unavailable", "warnings": []}}, False),  # no python3-uno
    ({"status": "ready", "word": {"status": "failed", "pages": 0, "error": "document.damaged", "warnings": []}}, False),  # no Writer screens
    ({"status": "ready"}, False), ({"error": "the read check said nothing"}, False)])
def test_verify_fails_when_the_word_file_isnt_read(read, passed):
    ok, detail = p.verify_word(read)
    assert ok is passed and ("ready" in detail) is passed


def test_the_test_word_file_is_a_word_file_with_a_comment():
    import io
    import zipfile
    from xml.dom import minidom
    with zipfile.ZipFile(io.BytesIO(p.test_docx())) as file:
        for name in file.namelist():
            minidom.parseString(file.read(name))  # well-formed, every part
        assert "word/comments.xml" in file.namelist() and b"commentReference" in file.read("word/document.xml")
        assert b"/word/comments.xml" in file.read("[Content_Types].xml")


def test_the_read_check_deletes_its_test_pdf_by_scope(tmp_path):
    """READ_CHECK runs inside suveryn-core's virtualenv; here against a stand-in for suveryn_rag with
    core's signatures (accept_upload and job by owner, deleting by Scope). Deleting with a plain owner
    string, as before core's cases, fails here as it did on the pod. The space is emptied before the
    upload too: an earlier run's leftover is the same file, which core would return instead of reading."""
    pkg = tmp_path / "suveryn_rag"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "config.py").write_text("class RagSettings:\n    @classmethod\n    def from_env(cls): return cls()\n")
    (pkg / "store.py").write_text(
        "from dataclasses import dataclass\n"
        "@dataclass(frozen=True)\nclass Scope:\n    owner: str | None = None\n    case_id: object = None\n"
        "    @classmethod\n    def personal(cls, owner): return cls(owner=owner)\n"
        "    def where(self): return ('owner = %s', (self.owner,))\n")
    (pkg / "service.py").write_text(
        "import types\nfrom suveryn_rag.store import Scope\n"
        "DELETED = []\n"
        "class DocumentService:\n"
        "    state, error = 'ready', None\n"
        "    def __init__(self, settings): pass\n"
        "    def start(self): pass\n"
        "    def accept_upload(self, src, filename, owner):\n"
        "        assert isinstance(owner, str)\n"
        "        assert src.read()[:4] == {'provisioning-check.pdf': b'%PDF', 'provisioning-check.docx': b'PK\\x03\\x04'}[filename]\n"
        "        return types.SimpleNamespace(id=filename)\n"
        "    def job(self, job_id, owner):\n"
        "        return types.SimpleNamespace(status='ready', pages=int(job_id.endswith('.pdf')), error=None, warnings=[], document_id='d1')\n"
        "    def delete(self, document_id, scope): scope.where(); DELETED.append(scope)\n"
        "    def delete_all(self, scope):\n"
        "        scope.where()\n"
        "        assert scope == Scope.personal('provisioning-check')\n"
        "        print('DELETED_ALL', flush=True); return 1\n")
    import base64
    r = subprocess.run([sys.executable, "-c", p.READ_CHECK, base64.b64encode(p.test_docx()).decode()], input=p.test_pdf(), capture_output=True,
                       env={"PYTHONPATH": str(tmp_path)}, timeout=60)
    out = r.stdout.decode()
    assert r.returncode == 0, r.stderr.decode()[-500:]
    assert out.count("DELETED_ALL") == 2  # a clean space before the upload, and after
    assert json.loads(out.strip().splitlines()[-1]) == {
        "state": "ready", "status": "ready", "pages": 1, "error": None, "warnings": [],
        "word": {"status": "ready", "pages": 0, "error": None, "warnings": []}}  # the PDF, then the Word file


def test_restarting_under_systemd_restarts_the_running_units(monkeypatch):
    """After an update the running gateway must come back on the new code: ``systemctl start`` leaves a
    running unit as it is, ``restart`` doesn't (and starts a stopped one, as on a first boot)."""
    calls = []
    monkeypatch.setattr(p, "systemd_running", lambda: True)
    monkeypatch.setattr(p, "run", lambda *cmd, **kw: calls.append(list(cmd)) or "")
    p.services("restart")
    assert ["systemctl", "restart", *p.UNITS] in calls
    assert ["systemctl", "start", "postgresql"] in calls and ["systemctl", "start", "nginx"] in calls


def test_restarting_with_the_test_runner_stops_then_starts(monkeypatch):
    """Without systemd (a test pod) a restart is a stop and a start: the start alone skipped a service that
    still ran, which is how an updated pod kept the old gateway."""
    real, done = p.services, []
    monkeypatch.setattr(p, "systemd_running", lambda: False)
    monkeypatch.setattr(p, "services", lambda action: done.append(action) if action != "restart" else real(action))
    real("restart")
    assert done == ["stop", "start"]


def test_first_boot_restarts_the_services():
    """first-boot is what install runs again after an update; it must not merely start what isn't running."""
    import inspect
    source = inspect.getsource(p.first_boot)
    assert 'services("restart")' in source and 'services("start")' not in source


# ---------------------------------------------------------------------------- the read-only system (#47)
def test_on_the_read_only_system_the_trust_bundle_holds_the_systems_cas_and_the_local_one(tmp_path, monkeypatch):
    system = tmp_path / "ca-certificates.crt"
    system.write_bytes(b"SYSTEM CAS\n")
    tls = tmp_path / "tls"
    tls.mkdir()
    (tls / "ca.crt").write_bytes(b"LOCAL CA\n")
    monkeypatch.setattr(p, "read_only_system", lambda: True)
    monkeypatch.setattr(p, "SYSTEM_CA_BUNDLE", system)
    monkeypatch.setattr(p, "TLS", tls)
    monkeypatch.setattr(p, "TRUST_BUNDLE", tls / "ca-bundle.crt")
    monkeypatch.setattr(p, "run", lambda *a, **k: pytest.fail(f"nothing is run on the read-only system: {a}"))
    p.trust_local_ca()
    assert (tls / "ca-bundle.crt").read_bytes() == b"SYSTEM CAS\n\nLOCAL CA\n"
    assert p.ca_bundle() == tls / "ca-bundle.crt"
    monkeypatch.setattr(p, "read_only_system", lambda: False)
    assert p.ca_bundle() == system  # an ordinary Ubuntu: its own bundle, which update-ca-certificates fills


def test_on_the_read_only_system_the_firewall_and_updates_are_the_images(monkeypatch, capsys):
    ran = []
    monkeypatch.setattr(p, "read_only_system", lambda: True)
    monkeypatch.setattr(p, "run", lambda *a, **k: ran.append(a))
    p.updates("connected")
    assert ran == [] and "sūveryn updates" in capsys.readouterr().out
    monkeypatch.setattr(p, "UPSTREAM_RESOLV", Path("/nonexistent"))
    with pytest.raises(SystemExit):
        p.firewall()  # stops at the resolver check, after the inbound step
    assert not any(a and a[0] == "ufw" for a in ran)


@pytest.mark.parametrize("release, pg", [("24.04", "16"), ("26.04", "18")])
def test_postgresqls_cluster_is_made_only_when_there_is_none(monkeypatch, release, pg):
    ran = []
    monkeypatch.setattr(p, "run", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(p, "systemd_running", lambda: False)
    monkeypatch.setattr(p, "ubuntu_release", lambda root=None: release)

    class Listed:
        def __init__(self, out):
            self.stdout = out
    monkeypatch.setattr(p.subprocess, "run", lambda *a, **k: Listed(f"{pg} main 5432 online postgres /var/lib/postgresql/{pg}/main\n"))
    p.ensure_cluster()
    assert ran == []
    monkeypatch.setattr(p.subprocess, "run", lambda *a, **k: Listed(""))
    p.ensure_cluster()
    assert ran == [("pg_createcluster", pg, "main")]


def test_each_supported_ubuntu_gets_its_own_postgresql_and_others_are_refused(tmp_path):
    """#57: 26.04's archive has PostgreSQL 18, 24.04's has 16; both with pgvector."""
    (tmp_path / "etc").mkdir()
    for release, pg in (("24.04", "16"), ("26.04", "18")):
        (tmp_path / "etc/os-release").write_text(f'NAME="Ubuntu"\nVERSION_ID="{release}"\n')
        assert p.ubuntu_release(tmp_path) == release and p.postgres_major(tmp_path) == pg
        packages = p.for_postgres(p.PACKAGES, pg)
        assert f"postgresql-{pg}" in packages and f"postgresql-{pg}-pgvector" in packages
        assert not any("{" in name for name in packages)
    (tmp_path / "etc/os-release").write_text('VERSION_ID="22.04"\n')
    with pytest.raises(SystemExit):
        p.postgres_major(tmp_path)
    (tmp_path / "etc/os-release").unlink()
    assert p.ubuntu_release(tmp_path) == ""


def test_keycloak_runs_on_java_21_wherever_it_starts():
    """26.04 also has newer Java; Keycloak is started on 21 by its unit and by provision's own runs (#57)."""
    unit = (HERE / "systemd" / "keycloak.service").read_text()
    assert f"Environment=JAVA_HOME={p.JAVA_HOME}" in unit
    assert "java-21-" in str(p.JAVA_HOME) and "openjdk-21-jre-headless" in p.RUNTIME_PACKAGES
    src = (HERE / "suveryn-provision").read_text()
    for call in ('"build", user="keycloak"', '"import", "--file"'):
        line = src[src.index(call):src.index("capture=True", src.index(call))]
        assert '"JAVA_HOME"' in line, call


def test_keycloak_outlives_a_stopped_database():
    """Round 2, finding 2: Requires=postgresql.service stopped Keycloak with PostgreSQL, and nothing
    started it again. Wants= keeps it running; Restart=always brings it back if it stops on its own."""
    unit = (HERE / "systemd" / "keycloak.service").read_text()
    lines = [line.strip() for line in unit.splitlines() if line.strip() and not line.startswith("#")]
    assert "Wants=postgresql.service" in lines and not any(line.startswith(("Requires=", "BindsTo=")) for line in lines)
    assert "Restart=always" in lines and "RestartSec=5" in lines and "StartLimitIntervalSec=0" in lines
    assert lines.index("StartLimitIntervalSec=0") < lines.index("[Service]")  # a [Unit] setting


def test_keycloak_stopped_by_systemd_is_not_failed():
    """Regression round of 25 November (suveryn-tracker#264): Java exits with 143 on SIGTERM, and a stop left the
    unit failed. 143 counts as success; Restart=always still doesn't restart a unit systemd stopped."""
    unit = (HERE / "systemd" / "keycloak.service").read_text()
    lines = [line.strip() for line in unit.splitlines() if line.strip() and not line.startswith("#")]
    assert "SuccessExitStatus=143" in lines and lines.index("SuccessExitStatus=143") > lines.index("[Service]")


def test_keycloak_never_serves_an_old_themes_gzip_copy():
    """VM check of 29 October, round 3, finding 1: Keycloak's gzip copies of the theme's files sit under a path
    that doesn't change with the theme, so browsers got the previous stylesheet after an install. The unit
    empties that cache before each start."""
    unit = (HERE / "systemd" / "keycloak.service").read_text()
    lines = [line.strip() for line in unit.splitlines() if line.strip() and not line.startswith("#")]
    pre = "ExecStartPre=/usr/bin/rm -rf /opt/keycloak/data/tmp/kc-gzip-cache"
    assert pre in lines and lines.index(pre) < lines.index("ExecStart=/opt/keycloak/bin/kc.sh start --optimized")
    assert str(p.KEYCLOAK) == "/opt/keycloak"


def test_the_readers_sudo_rule_has_no_requiretty():
    """26.04's sudo-rs refuses `!requiretty` (#57); Ubuntu's sudo never asked for a terminal anyway."""
    assert "requiretty" not in p.reader_sudoers()


def prebuilt_tree(root: Path) -> None:
    o = root / "opt"
    for f, text in (("suveryn/core/.suveryn-built", p.core_built_as()), ("suveryn/llama.cpp/.suveryn-built", p.llama_built_as()),
                    ("keycloak/.suveryn-built", p.keycloak_built_as()), ("suveryn/ui/.suveryn-built", p.ui_built_as()),
                    ("suveryn/core/.venv/bin/suveryn-gateway", ""), ("suveryn/core/.venv/bin/python", ""),
                    ("suveryn/llama.cpp/build/bin/llama-server", ""), ("keycloak/bin/kc.sh", ""), ("suveryn/ui/index.html", ""),
                    ("suveryn/lib/cuda/libcudart.so.13", ""), ("suveryn/hf/hub/models--x/config.json", "")):
        (o / f).parent.mkdir(parents=True, exist_ok=True)
        (o / f).write_text(text)


def test_the_prebuilt_services_must_be_the_pinned_ones_and_complete(tmp_path):
    prebuilt_tree(tmp_path)
    assert p.prebuilt_problems(tmp_path) == []
    (tmp_path / "opt/suveryn/core/.suveryn-built").write_text("suveryn-core@0000000\n")
    (tmp_path / "opt/suveryn/lib/cuda/libcudart.so.13").unlink()
    (tmp_path / "opt/suveryn/core/.git").mkdir()
    problems = p.prebuilt_problems(tmp_path)
    assert len(problems) == 3
    assert "suveryn-core@0000000, not suveryn-core@" in problems[0]
    assert "no CUDA runtime" in problems[1] and "no git history" in problems[2]


def test_on_the_read_only_system_the_models_and_units_are_the_images(monkeypatch, tmp_path):
    monkeypatch.setattr(p, "read_only_system", lambda: True)
    assert p.hf_home() == Path("/opt/suveryn/hf")
    monkeypatch.setattr(p, "read_only_system", lambda: False)
    assert p.hf_home() == Path("/var/lib/suveryn/hf")


def test_keycloaks_host_name_comes_from_its_environment_not_its_configuration_file():
    src = (HERE / "suveryn-provision").read_text()
    first_boot_part = src[src.index("def keycloak(public_url"):src.index("def reader_sudoers")]
    assert '"KC_HOSTNAME": f"https://{host}/idp"' in first_boot_part
    assert "keycloak.conf\").write_text" not in first_boot_part and "conf\" / \"keycloak.conf\").write" not in first_boot_part


def test_keycloak_checks_a_pooled_connection_before_using_it():
    """After PostgreSQL restarted, Keycloak's first request failed on a dead pooled connection: the person signing in
    got its error page (suveryn-core's end-to-end lifecycle scenario, 2 November 2026). The setting lives in
    keycloak/quarkus.properties, which provisioning copies beside keycloak.conf, also onto a prebuilt Keycloak."""
    props = (HERE.parent / "keycloak" / "quarkus.properties").read_text()
    assert "quarkus.datasource.jdbc.validate-on-borrow=true" in props.replace(" ", "")
    src = (HERE / "suveryn-provision").read_text()
    software = src[src.index("def keycloak_software"):src.index("def keycloak(public_url")]
    assert software.count('"quarkus.properties"') >= 2  # before the prebuilt early return, and with keycloak.conf


def test_the_language_models_come_from_an_installed_bundle_where_it_is(tmp_path, monkeypatch, capsys):
    """The read-only system's one path (#47): the installer's bundle, used where it is, never copied."""
    data = b"weights"
    import hashlib
    m = {"id": "x", "file": "x.gguf", "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    monkeypatch.setattr(p, "BUNDLES", tmp_path / "bundles")
    assert p.bundled(m) is None
    f = tmp_path / "bundles" / "model" / "x" / "1" / "x.gguf"
    f.parent.mkdir(parents=True)
    f.write_bytes(b"changed")
    assert p.bundled(m) is None  # the wrong size or hash: not this model
    f.write_bytes(data)
    assert p.bundled(m) == f


@with_core
def test_a_model_from_a_bundle_is_loaded_where_the_bundle_has_it(monkeypatch, tmp_path):
    monkeypatch.setattr(p, "CORE", CORE)
    f = tmp_path / "bundles" / "model" / "x" / "1" / "x.gguf"
    assert f"model = {f}" in p.presets([{"id": "x", "file": "x.gguf", "path": str(f), "default": True,
                                         "llama_server_args": "-ngl 99"}])


@with_core
def test_a_manifest_whose_options_cant_be_written_stops_provisioning_with_a_message(monkeypatch):
    monkeypatch.setattr(p, "CORE", CORE)
    for model in ({"id": "x", "file": "x.gguf"}, {"id": "x", "file": "x.gguf", "llama_server_args": "65536"}):
        with pytest.raises(SystemExit):
            p.presets([model])


def test_on_the_read_only_system_an_air_gapped_first_boot_without_a_bundle_says_where_the_models_come_from(tmp_path, monkeypatch):
    core = tmp_path / "core"
    (core / "models").mkdir(parents=True)
    (core / "models" / "manifest.json").write_text(json.dumps({"models": [
        {"id": "x", "role": "llm", "file": "x.gguf", "size_bytes": 1, "sha256": "0" * 64, "source": "https://example"}]}))
    monkeypatch.setattr(p, "CORE", core)
    monkeypatch.setattr(p, "BUNDLES", tmp_path / "bundles")
    monkeypatch.setattr(p, "read_only_system", lambda: True)
    monkeypatch.setattr(p, "download", lambda *a, **k: pytest.fail("no download when air-gapped"))
    with pytest.raises(SystemExit):
        p.llm_models(None, "air-gapped", staging=False)


def test_a_model_file_is_downloaded_at_the_manifests_revision(tmp_path, monkeypatch):
    """suveryn-tracker#134: the publisher replaced a file under the same name; main no longer held the pinned one."""
    core = tmp_path / "core"
    (core / "models").mkdir(parents=True)
    model = {"id": "x", "role": "llm", "file": "x.gguf", "size_bytes": 1, "sha256": "0" * 64, "source": "https://example/x"}
    (core / "models" / "manifest.json").write_text(json.dumps({"models": [
        {**model, "revision": "a" * 40}, {**model, "id": "y", "file": "y.gguf"}]}))
    (tmp_path / "models").mkdir()
    for name, value in (("CORE", core), ("BUNDLES", tmp_path / "bundles"), ("MODELS", tmp_path / "models")):
        monkeypatch.setattr(p, name, value)
    monkeypatch.setattr(p, "read_only_system", lambda: False)
    asked = []
    monkeypatch.setattr(p, "download", lambda url, dest, *a, **k: (asked.append(url), dest.write_bytes(b"x")))
    p.llm_models(None, "connected")
    assert asked == [f"https://example/x/resolve/{'a' * 40}/x.gguf",
                     "https://example/x/resolve/main/y.gguf"]  # a manifest from before the revisions


# ---------------------------------------------------------------------------- a model of several files (#336)
def three_files(tmp_path, monkeypatch, wrong_second=False):
    """A core whose manifest gives one model as three files, as Qwen4 is (suveryn-tracker#335), and those files on
    media: the second changed when asked. Returns the media folder."""
    import hashlib
    data = {f"m-0000{i}-of-00003.gguf": f"part {i}".encode() * 1000 for i in (1, 2, 3)}
    files = [{"file": name, "size_bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()} for name, b in data.items()]
    core = tmp_path / "core"
    (core / "models").mkdir(parents=True)
    (core / "models" / "manifest.json").write_text(json.dumps({"models": [
        {"id": "three", "role": "llm", "default": True, "source": "https://example/three", "revision": "b" * 40,
         "files": files}]}))
    media = tmp_path / "media"
    media.mkdir()
    for name, b in data.items():
        (media / name).write_bytes(b.replace(b"part 2", b"PART 2") if wrong_second and name.startswith("m-00002") else b)
    (tmp_path / "models").mkdir()
    for name, value in (("CORE", core), ("BUNDLES", tmp_path / "bundles"), ("MODELS", tmp_path / "models")):
        monkeypatch.setattr(p, name, value)
    monkeypatch.setattr(p, "read_only_system", lambda: False)
    return media


def test_a_model_of_three_files_is_copied_from_media_file_by_file_and_given_its_first(tmp_path, monkeypatch):
    media = three_files(tmp_path, monkeypatch)
    (llm,) = p.llm_models(media, "air-gapped")
    assert llm["path"] == str(tmp_path / "models" / "m-00001-of-00003.gguf")
    assert sorted(f.name for f in (tmp_path / "models").iterdir()) == [f"m-0000{i}-of-00003.gguf" for i in (1, 2, 3)]


def test_a_wrong_second_file_stops_the_model_with_that_file_named(tmp_path, monkeypatch, capsys):
    media = three_files(tmp_path, monkeypatch, wrong_second=True)
    with pytest.raises(SystemExit):
        p.llm_models(media, "air-gapped")
    err = capsys.readouterr().err
    assert "m-00002-of-00003.gguf from" in err and "doesn't match" in err
    assert not (tmp_path / "models" / "m-00002-of-00003.gguf").exists()  # deleted, never left for llama-server


def test_every_file_of_a_model_is_downloaded_at_the_manifests_revision(tmp_path, monkeypatch):
    three_files(tmp_path, monkeypatch)
    asked = []
    monkeypatch.setattr(p, "download", lambda url, dest, sha, size: (asked.append((url, size)), dest.write_bytes(b"x")))
    (llm,) = p.llm_models(None, "connected")
    assert [u for u, _ in asked] == [f"https://example/three/resolve/{'b' * 40}/m-0000{i}-of-00003.gguf" for i in (1, 2, 3)]
    assert [size for _, size in asked] == [6000, 6000, 6000] and llm["path"].endswith("m-00001-of-00003.gguf")


def test_a_bundle_is_used_only_when_it_has_every_file_of_the_model_in_one_folder(tmp_path, monkeypatch):
    media = three_files(tmp_path, monkeypatch)
    m = json.loads((tmp_path / "core" / "models" / "manifest.json").read_text())["models"][0]
    one, other = tmp_path / "bundles" / "model" / "three" / "1", tmp_path / "bundles" / "model" / "three" / "2"
    one.mkdir(parents=True)
    other.mkdir(parents=True)
    shutil.copy(media / "m-00001-of-00003.gguf", one)
    shutil.copy(media / "m-00002-of-00003.gguf", one)
    shutil.copy(media / "m-00003-of-00003.gguf", other)
    assert p.bundled(m) is None  # the third is in another bundle: llama-server wouldn't find it beside the first
    shutil.copy(media / "m-00003-of-00003.gguf", one)
    (one / "m-00002-of-00003.gguf").write_bytes(b"changed")
    assert p.bundled(m) is None  # the second doesn't match
    shutil.copy(media / "m-00002-of-00003.gguf", one)
    assert p.bundled(m) == one / "m-00001-of-00003.gguf"


def bundle_with_a_wrong_second_file(tmp_path, monkeypatch):
    media = three_files(tmp_path, monkeypatch)
    folder = tmp_path / "bundles" / "model" / "three" / "1"
    folder.mkdir(parents=True)
    for f in media.iterdir():
        shutil.copy(f, folder)
    (folder / "m-00002-of-00003.gguf").write_bytes(b"changed")
    return folder


def test_a_bundle_with_a_wrong_file_stops_an_air_gapped_appliance_with_that_file_named(tmp_path, monkeypatch, capsys):
    bundle_with_a_wrong_second_file(tmp_path, monkeypatch)
    monkeypatch.setattr(p, "read_only_system", lambda: True)
    with pytest.raises(SystemExit):
        p.llm_models(None, "air-gapped", staging=False)
    err = capsys.readouterr().err
    assert "m-00002-of-00003.gguf doesn't match" in err and "m-00001-of-00003.gguf doesn't" not in err


def test_a_connected_appliance_says_which_bundle_file_is_wrong_before_it_downloads(tmp_path, monkeypatch, capsys):
    bundle_with_a_wrong_second_file(tmp_path, monkeypatch)
    monkeypatch.setattr(p, "download", lambda url, dest, *a: dest.write_bytes(b"x"))
    p.llm_models(None, "connected")
    out = capsys.readouterr().out
    assert "m-00002-of-00003.gguf doesn't match" in out and "not from that bundle; downloaded instead" in out


def test_a_model_of_one_file_in_the_files_list_is_copied_and_checked(tmp_path, monkeypatch):
    """Mistral as core's manifest gives it since #335: a list of one file."""
    import hashlib
    data = b"one file" * 100
    core = tmp_path / "core"
    (core / "models").mkdir(parents=True)
    (core / "models" / "manifest.json").write_text(json.dumps({"models": [
        {"id": "one", "role": "llm", "source": "https://example/one",
         "files": [{"file": "one.gguf", "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}]}]}))
    media = tmp_path / "media"
    media.mkdir()
    (media / "one.gguf").write_bytes(data)
    (tmp_path / "models").mkdir()
    for name, value in (("CORE", core), ("BUNDLES", tmp_path / "bundles"), ("MODELS", tmp_path / "models")):
        monkeypatch.setattr(p, name, value)
    monkeypatch.setattr(p, "read_only_system", lambda: False)
    (llm,) = p.llm_models(media, "air-gapped")
    assert llm["path"] == str(tmp_path / "models" / "one.gguf")
    (media / "one.gguf").write_bytes(b"other" * 160)  # the same size, another content
    (tmp_path / "models" / "one.gguf").unlink()
    with pytest.raises(SystemExit):
        p.llm_models(media, "air-gapped")


@with_core
def test_the_presets_point_llama_server_at_a_models_first_file(monkeypatch):
    monkeypatch.setattr(p, "CORE", CORE)
    model = {"id": "three", "default": True, "llama_server_args": "-ngl 99",
             "files": [{"file": f"m-0000{i}-of-00003.gguf"} for i in (1, 2, 3)]}
    assert f"model = {p.MODELS / 'm-00001-of-00003.gguf'}" in p.presets([model])


def test_the_read_only_images_python_is_uvs_own_and_the_build_host_has_java():
    """Pod check of #47: uv took the build host's Python (the venv pointed at /usr/local/bin), and
    Keycloak's build found no java."""
    src = (HERE / "suveryn-provision").read_text()
    core = src[src.index("def suveryn_core("):src.index("def cuda_libraries(")]
    assert '"UV_PYTHON_PREFERENCE": "only-managed"' in core
    assert "openjdk-21-jre-headless" in p.BUILD_HOST_PACKAGES
    main = src[src.index('if a.command == "prebuild":'):]
    assert main.index("build_host_packages()") < main.index("keycloak_software()")


def test_installing_core_says_what_it_was_built_from(tmp_path, monkeypatch):
    """Round 2, finding 4: Status reads the version from /opt/suveryn/core/.suveryn-built, which only the
    image's prebuild wrote; an install with the provisioning left it out and Status showed none."""
    core = tmp_path / "core"
    core.mkdir()
    monkeypatch.setattr(p, "CORE", core)
    monkeypatch.setattr(p, "install_uv", lambda: None)
    commit = p.VERSIONS["suveryn_core"]["commit"]
    monkeypatch.setattr(p, "run", lambda *a, **k: commit + "\n" if "rev-parse" in a else "")
    p.suveryn_core(hf=tmp_path / "hf")
    assert (core / ".suveryn-built").read_text() == p.core_built_as() == f"suveryn-core@{commit}\n"


def test_llama_server_needing_a_library_the_image_lacks_stops_the_prebuild(tmp_path, monkeypatch):
    """VM check of #47: built with NCCL, llama-server couldn't start in the image (libnccl.so.2 not found)."""
    (tmp_path / "build" / "bin").mkdir(parents=True)
    monkeypatch.setattr(p, "LLAMA", tmp_path)
    ldd = ("\tlibcudart.so.12 => /usr/local/cuda/lib64/libcudart.so.12 (0x1)\n"
           "\tlibcuda.so.1 => not found\n\tlibnccl.so.2 => not found\n")
    monkeypatch.setattr(p, "run", lambda *a, **k: ldd)
    with pytest.raises(SystemExit):
        p.cuda_libraries(tmp_path / "out")
    copied = []
    monkeypatch.setattr(p, "run", lambda *a, **k: ldd.replace("\tlibnccl.so.2 => not found\n", "") if a[0] == "ldd" else "")
    monkeypatch.setattr(p.shutil, "copy2", lambda src, dst: copied.append(Path(dst).name))
    assert p.cuda_libraries(tmp_path / "out") == ["libcudart.so.12"]  # the driver's libcuda.so.1 is the image's own
    assert copied == ["libcudart.so.12"]


def test_on_systemd_the_site_is_reloaded_and_the_backup_timer_runs_at_once(monkeypatch, tmp_path):
    """VM check of #33: nginx kept Ubuntu's default site, the timer waited for a reboot, and the backup
    service couldn't read a checkout in /root (ProtectHome)."""
    ran = []
    monkeypatch.setattr(p, "systemd_running", lambda: True)
    monkeypatch.setattr(p, "run", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(p.subprocess, "run", lambda *a, **k: type("R", (), {"returncode": 0})())
    p.services("restart")
    assert ("systemctl", "reload", "nginx") in ran
    ran.clear()
    monkeypatch.setattr(p, "read_only_system", lambda: False)
    monkeypatch.setattr(p, "REPO", Path("/root/suveryn-appliance"))
    written = {}
    monkeypatch.setattr(p.Path, "write_text", lambda self, text: written.__setitem__(str(self), text))
    monkeypatch.setattr(p.Path, "read_text", lambda self: (HERE.parent / "backup" / self.parent.name / self.name).read_bytes().decode())
    p.backup_service()
    unit = written["/etc/systemd/system/suveryn-backup.service"]
    assert "/root/suveryn-appliance/backup/suveryn-backup run" in unit and "ProtectHome=read-only" in unit
    assert ("systemctl", "enable", "--now", "suveryn-backup.timer", "suveryn-backup-key-test.path", "suveryn-backup-request.path") in ran
    assert "suveryn-backup-key-test.service" in "".join(written) and "/run/suveryn/backup-key-test" in written["/etc/tmpfiles.d/suveryn-backup.conf"]


def test_the_clock_requests_are_installed_from_this_checkout(monkeypatch):
    """The clock's corrections (clock/): its units from this checkout, readable in /root, the path unit started at
    once, and the folder the gateway leaves its requests in."""
    ran = []
    monkeypatch.setattr(p, "systemd_running", lambda: True)
    monkeypatch.setattr(p, "run", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(p, "read_only_system", lambda: False)
    monkeypatch.setattr(p, "REPO", Path("/root/suveryn-appliance"))
    written = {}
    monkeypatch.setattr(p.Path, "write_text", lambda self, text: written.__setitem__(str(self), text))
    monkeypatch.setattr(p.Path, "read_text", lambda self: (HERE.parent / "clock" / self.parent.name / self.name).read_bytes().decode())
    p.clock_service()
    unit = written["/etc/systemd/system/suveryn-clock-request.service"]
    assert "/root/suveryn-appliance/clock/suveryn-clock request" in unit and "ProtectHome=read-only" in unit
    assert "CapabilityBoundingSet=CAP_SYS_TIME CAP_DAC_OVERRIDE" in unit
    assert ("systemctl", "enable", "--now", "suveryn-clock-request.path") in ran
    assert "/run/suveryn/clock-requests" in written["/etc/tmpfiles.d/suveryn-clock.conf"]


def test_the_temporary_keycloak_administrator_goes_once_the_office_has_its_own(monkeypatch, tmp_path):
    """#55: suveryn-setup (master realm) deleted after setup, and its password out of keycloak.env."""
    deleted, written = [], {}
    monkeypatch.setattr(p, "ETC", tmp_path)
    (tmp_path / "keycloak.env").write_text("KC_HOSTNAME=https://x/idp\nKC_DB_PASSWORD=db\n"
                                            "KC_BOOTSTRAP_ADMIN_USERNAME=suveryn-setup\nKC_BOOTSTRAP_ADMIN_PASSWORD=pw\n")
    monkeypatch.setattr(p, "directory_auth", lambda gw: {"Authorization": "Bearer d"})
    monkeypatch.setattr(p, "keycloak_admin", lambda: {"Authorization": "Bearer a"})
    office_admins = []

    def http(url, headers=None, data=None, timeout=10):
        if "roles/suveryn-admin/users" in url:
            return 200, json.dumps(office_admins).encode()
        if "realms/master/users?username=suveryn-setup" in url:
            return 200, json.dumps([{"id": "u1"}]).encode()
        return 404, b""
    monkeypatch.setattr(p, "http", http)
    monkeypatch.setattr(p.urllib.request, "urlopen", lambda req, timeout=10: deleted.append((req.get_method(), req.full_url)))
    monkeypatch.setattr(p, "write_env", lambda path, values, owner, mode=0o600, header="": written.update(values))
    p.retire_bootstrap_admin({})
    assert deleted == [] and written == {}  # no administrator of the office's own yet: kept
    office_admins.append({"id": "alice"})
    p.retire_bootstrap_admin({})
    assert deleted == [("DELETE", "http://127.0.0.1:8180/idp/admin/realms/master/users/u1")]
    assert written == {"KC_HOSTNAME": "https://x/idp", "KC_DB_PASSWORD": "db"}


def test_without_the_temporary_administrator_verify_says_the_sign_in_check_was_not_run():
    src = (HERE / "suveryn-provision").read_text()
    part = src[src.index("def verify_proxy("):src.index("def verify_sign_in(")]
    assert "if admin_password:" in part and "not checked: the temporary administrator was removed" in part
    first_boot = src[src.index("def first_boot("):src.index("def first_boot_config(")]
    assert first_boot.index("verify(a.public_url)") < first_boot.index("retire_bootstrap_admin(") < first_boot.index("FIRST_BOOT_DONE.write_text")
    assert "if ok and not staging:" in first_boot  # a test machine keeps it


def test_a_machine_installed_under_an_earlier_pin_gets_the_pinned_llama_cpp_built_again(tmp_path, monkeypatch):
    """suveryn-tracker#337: the llama.cpp pin moved for the first time. An existing clone at the earlier commit
    stopped the installation; now the pinned tag is fetched and checked out, and the earlier build goes."""
    (tmp_path / ".git").mkdir()
    (tmp_path / "build" / "bin").mkdir(parents=True)
    (tmp_path / "build" / "bin" / "llama-server").write_text("the earlier pin's")
    (tmp_path / "build" / "CMakeCache.txt").write_text("LLAMA_USE_PREBUILT_UI:BOOL=OFF\n")
    monkeypatch.setattr(p, "LLAMA", tmp_path)
    monkeypatch.setattr(p, "for_image", lambda: False)
    monkeypatch.setattr(p, "cuda_stub_dir", lambda: None)
    v, ran, head = p.VERSIONS["llama_cpp"], [], ["0" * 40]

    def run(*a, **k):
        ran.append(a)
        if "checkout" in a:
            head[0] = v["commit"]
        return head[0]
    monkeypatch.setattr(p, "run", run)
    p.llama_server()
    assert any("fetch" in a and f"refs/tags/{v['tag']}:refs/tags/{v['tag']}" in a for a in ran)
    assert any("checkout" in a and v["tag"] in a for a in ran)
    assert not (tmp_path / "build" / "bin" / "llama-server").exists() and any(a[0] == "cmake" for a in ran)
    head[0], fetched = "1" * 40, lambda a: "fetch" in a
    monkeypatch.setattr(p, "run", lambda *a, **k: (ran.append(a), head[0])[1])  # a tag that isn't the pinned commit
    with pytest.raises(SystemExit):
        p.llama_server()
    ran.clear()
    head[0] = v["commit"]  # at the pin already: nothing fetched
    p.llama_server()
    assert not any(fetched(a) for a in ran)


def test_uv_keycloak_and_node_from_another_pin_are_replaced_and_never_recorded_as_the_pinned_ones(tmp_path, monkeypatch):
    """suveryn-tracker#337: a machine installed under earlier pins kept its uv, Keycloak and Node, rebuilt with them, and
    recorded the new versions. What is there from another pin, or of no known version, goes and is installed again;
    what is the pinned one stays. On the read-only system nothing can be replaced, and it stops."""
    monkeypatch.setattr(p, "read_only_system", lambda: False)
    monkeypatch.setattr(p, "note", lambda *a: None)
    folder = tmp_path / "keycloak"
    (folder / "bin").mkdir(parents=True)
    assert p.another_pins("Keycloak", "26.8.1", "26.8.2", folder) and not folder.exists()
    binary = tmp_path / "uv"
    binary.write_text("")
    assert p.another_pins("uv", None, "0.13.15", binary) and not binary.exists()
    binary.write_text("")
    assert not p.another_pins("uv", "0.13.15", "0.13.15", binary) and binary.exists()
    monkeypatch.setattr(p, "read_only_system", lambda: True)
    with pytest.raises(SystemExit):
        p.another_pins("uv", "0.13.7", "0.13.15", binary)
    assert binary.exists()
    # each step asks it, with what is installed: uv and Node by their own word, Keycloak by the record of its unpacking
    # (before #337, of its last build)
    monkeypatch.setattr(p, "read_only_system", lambda: False)
    asked = []
    monkeypatch.setattr(p, "another_pins", lambda what, was, pinned, path: (asked.append((what, was, pinned)), False)[1])
    monkeypatch.setattr(p, "UV", binary)
    monkeypatch.setattr(p, "says_version", lambda b: "uv 0.13.7 (abc 2026-11-01)" if b == binary else "v22.23.4")
    p.install_uv()
    assert asked == [("uv", "0.13.7", p.VERSIONS["uv"]["version"])]


class _Archive:
    """Stands in for a downloaded archive: unpacking makes the folder the real one holds, with its program."""

    def __init__(self, folder: str, program: str, unpacked: list):
        self.folder, self.program, self.unpacked = folder, program, unpacked

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extractall(self, where, filter=None):
        target = Path(where) / self.folder
        (target / "bin").mkdir(parents=True)
        (target / "bin" / self.program).write_text("pinned")
        for sub in ("conf", "providers"):
            (target / sub).mkdir()
        self.unpacked.append(self.folder)


@pytest.mark.parametrize(("version_file", "build_record", "replaced"), [
    (None, "keycloak 26.8.1; theme from suveryn-brand@abc\n", True),    # installed before #337, under the earlier pin
    (None, None, True),                                                  # no record at all: unknown, so replaced
    ("26.8.1", "keycloak PINNED; theme from suveryn-brand@abc\n", True),  # a record that claims the pin, wrongly
    ("PINNED", None, False),                                             # the pinned one, not built yet: kept, built
    (None, "keycloak PINNED; theme from suveryn-brand@old\n", False),    # only the theme moved: kept, built again
])
def test_a_keycloak_from_another_pin_is_unpacked_again_before_it_is_built(tmp_path, monkeypatch, version_file, build_record,
                                                                         replaced):
    """suveryn-tracker#337: the Keycloak in place is the pinned one, by the record of its unpacking or, on a machine from
    before, of its last build; any other is removed and the pinned archive unpacked, and only then is it built and
    recorded."""
    pinned = p.VERSIONS["keycloak"]["version"]
    home = tmp_path / "keycloak"
    for sub in ("bin", "conf", "providers"):
        (home / sub).mkdir(parents=True)
    (home / "bin" / "kc.sh").write_text("in place")
    if version_file:
        (home / ".suveryn-version").write_text(version_file.replace("PINNED", pinned) + "\n")
    if build_record:
        (home / ".suveryn-built").write_text(build_record.replace("PINNED", pinned))
    unpacked = []
    monkeypatch.setattr(p, "KEYCLOAK", home)
    monkeypatch.setattr(p, "VAR", tmp_path / "var")
    monkeypatch.setattr(p, "read_only_system", lambda: False)
    monkeypatch.setattr(p, "download", lambda *a, **k: None)
    monkeypatch.setattr(p, "run", lambda *a, **k: "")
    monkeypatch.setattr(p.shutil, "copy2", lambda *a, **k: None)  # the theme, built elsewhere
    monkeypatch.setattr(p.tarfile, "open", lambda *a, **k: _Archive(f"keycloak-{pinned}", "kc.sh", unpacked))
    p.keycloak_software()
    assert bool(unpacked) is replaced
    assert (home / "bin" / "kc.sh").read_text() == ("pinned" if replaced else "in place")
    assert (home / ".suveryn-built").read_text() == p.keycloak_built_as()
    if replaced:
        assert (home / ".suveryn-version").read_text() == pinned + "\n"


@pytest.mark.parametrize(("says", "replaced"), [("v22.23.4", True), ("", True), ("vPINNED", False)])
def test_a_node_from_another_pin_is_unpacked_again_before_the_chat_ui_is_built(tmp_path, monkeypatch, says, replaced):
    """suveryn-tracker#337: the chat UI is built with the pinned Node, never with one left by an earlier pin (or one
    that doesn't say its version) and then recorded as the pinned one."""
    v = p.VERSIONS["node"]
    node = tmp_path / "opt" / "node"
    (node / "bin").mkdir(parents=True)
    (node / "bin" / "node").write_text("in place")
    unpacked = []
    monkeypatch.setattr(p, "OPT", tmp_path / "opt")
    monkeypatch.setattr(p, "NODE", node)
    monkeypatch.setattr(p, "UI", tmp_path / "opt" / "ui")
    monkeypatch.setattr(p, "VAR", tmp_path / "var")
    monkeypatch.setattr(p, "read_only_system", lambda: False)
    monkeypatch.setattr(p, "says_version", lambda b: says.replace("PINNED", v["version"]))
    monkeypatch.setattr(p, "download", lambda *a, **k: None)
    monkeypatch.setattr(p, "run", lambda *a, **k: "")
    monkeypatch.setattr(p.shutil, "copytree", lambda src, dst, **k: Path(dst).mkdir(parents=True))
    monkeypatch.setattr(p.tarfile, "open", lambda *a, **k: _Archive(Path(v["url"]).name.removesuffix(".tar.xz"), "node", unpacked))
    p.chat_ui()
    assert bool(unpacked) is replaced
    assert (node / "bin" / "node").read_text() == ("pinned" if replaced else "in place")
    assert (tmp_path / "opt" / "ui" / ".suveryn-built").read_text() == p.ui_built_as()


def test_llama_server_is_built_without_llama_cpps_own_web_page(tmp_path, monkeypatch):
    """suveryn-tracker#224: the page is downloaded during the build, unpinned, and unused. A build folder made
    with it (a leftover, or a half download that stopped the build) starts again."""
    (tmp_path / ".git").mkdir()
    build = tmp_path / "build"
    monkeypatch.setattr(p, "LLAMA", tmp_path)
    monkeypatch.setattr(p, "for_image", lambda: False)
    monkeypatch.setattr(p, "cuda_stub_dir", lambda: None)
    ran = []
    monkeypatch.setattr(p, "run", lambda *a, **k: (ran.append(a), p.VERSIONS["llama_cpp"]["commit"])[1])
    p.llama_server()
    configure = next(a for a in ran if a[0] == "cmake" and "-S" in a)
    assert "-DLLAMA_USE_PREBUILT_UI=OFF" in configure and "-DLLAMA_BUILD_UI=OFF" in configure
    for cache, rebuilt in (("LLAMA_USE_PREBUILT_UI:BOOL=ON\n", True), ("", True),
                           ("LLAMA_USE_PREBUILT_UI:BOOL=OFF\n", False)):
        (build / "bin").mkdir(parents=True, exist_ok=True)
        (build / "bin" / "llama-server").write_text("")
        (build / "CMakeCache.txt").write_text(cache)
        ran.clear()
        p.llama_server()
        assert any(a[0] == "cmake" for a in ran) is rebuilt, cache


def test_a_test_machines_nginx_conf_gets_sites_enabled_and_an_appliance_stops(tmp_path, monkeypatch, capsys):
    """suveryn-tracker#225: RunPod's own nginx.conf doesn't load sites-enabled/; one function adds it, on test machines only."""
    conf = tmp_path / "nginx.conf"
    conf.write_text("events {}\nhttp {\n    include mime.types;\n}\n")
    monkeypatch.setattr(p, "NGINX", tmp_path)
    monkeypatch.setattr(p, "run", lambda *a, **k: "server_name x;" if "include /etc/nginx/sites-enabled/*;" in conf.read_text() else "")
    with pytest.raises(SystemExit):
        p.sites_loaded("server_name x;")  # an appliance: a missing line is a fault
    assert "sites-enabled" not in conf.read_text()
    p.sites_loaded("server_name x;", test_machine=True)
    assert "added, as on Ubuntu" in capsys.readouterr().out
    p.sites_loaded("server_name x;", test_machine=True)  # once only
    assert "added" not in capsys.readouterr().out
    assert conf.read_text().count("include /etc/nginx/sites-enabled/*;") == 1
    assert conf.read_text().index("http {") < conf.read_text().index("sites-enabled")
    conf.write_text("http {\n    include /etc/nginx/sites-enabled/*.conf;\n}\n")
    assert p.add_sites_enabled() is False  # a narrower include is left alone (sites_loaded then stops)
    conf.unlink()
    with pytest.raises(SystemExit):
        p.add_sites_enabled()


@pytest.mark.parametrize("staging", [True, False])
def test_first_boot_tells_the_reverse_proxy_whether_this_is_a_test_machine(staging, monkeypatch):
    """suveryn-tracker#225: install and first-boot --test-machine are test machines; the office's first boot isn't."""
    got = {}

    class Reached(Exception):
        pass

    def reverse_proxy(host, test_machine=False):
        got.update(host=host, test_machine=test_machine)
        raise Reached
    for name, value in (("gpu_cards", lambda: []), ("gpu_verdict", lambda names, site: (True, "ok")),
                        ("core_models", lambda: {"models": [{"id": "m", "role": "llm", "default": True}]}),
                        ("network_mode", lambda *a: None), ("firewall", lambda: None), ("updates", lambda mode: None),
                        ("postgres", lambda: ("db", "pw")), ("keycloak", lambda *a: {}), ("llm_models", lambda *a: []),
                        ("packs", lambda *a: None), ("tls", lambda *a: None), ("reverse_proxy", reverse_proxy)):
        monkeypatch.setattr(p, name, value)
    monkeypatch.setattr(p.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "connected\n", ""))
    args = type("A", (), {"site": "test", "public_url": "https://x.test", "network_mode": "connected", "outbound": "all",
                          "models_from": None, "packs_from": None, "tls_cert": None, "tls_key": None})()
    with pytest.raises(Reached):
        p.first_boot(args, staging=staging)
    assert got == {"host": "x.test", "test_machine": staging}
    src = (HERE / "suveryn-provision").read_text()
    assert src.count("first_boot(a, staging=True)") == 1  # install
    assert "first_boot(a, staging=a.test_machine)" in src


def test_the_images_llama_server_carries_machine_code_for_every_office_card():
    """CUDA 13 with driver 580: a card without machine code would need the driver to compile a newer CUDA 13's
    intermediate code, which 580 can't (#57). So every generation an office card can be is listed."""
    assert p.IMAGE_CUDA_ARCHITECTURES.split(";") == ["80", "86", "89", "90", "120"]
    src = (HERE / "suveryn-provision").read_text()
    assert '"native" if on_target else IMAGE_CUDA_ARCHITECTURES' in src


def test_a_step_after_the_restore_that_fails_says_the_backup_itself_is_back(monkeypatch, capsys, tmp_path):
    """Pod check of 27 October 2026, finding 3: the network mode failed after the restore (nft in a container),
    and exit 1 read as if nothing had been restored."""
    monkeypatch.setattr(p, "postgres", lambda: None)
    monkeypatch.setattr(p, "step", lambda text: None)
    monkeypatch.setattr(p, "install_service_units", lambda: None)
    monkeypatch.setattr(p, "install_network_mode_tool", lambda: None)
    monkeypatch.setattr(p.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "restored the backup\n", ""))
    monkeypatch.setattr(p, "after_restore", lambda: p.fail("suveryn-network-mode: nft -f - failed (1)"))
    args = type("A", (), {"settings": tmp_path / "backups.json", "share_secret": None, "backup": "newest",
                          "identity": tmp_path / "key"})()
    with pytest.raises(SystemExit) as e:
        p.restore(args)
    err = capsys.readouterr().err
    assert e.value.code == 1 and "nft -f - failed" in err and "the backup itself is restored" in err


def test_a_machine_that_has_only_run_image_can_be_restored(monkeypatch, tmp_path):
    """VM regression of 29 October, finding 2: the restore needed the services' units and the network-mode tool,
    which only first boot installed. image installs both now, and restore makes sure of them first (a machine
    imaged earlier); after the restore the site is written again where this machine keeps it."""
    src = (HERE / "suveryn-provision").read_text()
    image = src[src.index("def image("):src.index("BACKUP_UNITS =")]
    assert "install_service_units()" in image and "install_network_mode_tool()" in image
    calls = []
    monkeypatch.setattr(p, "postgres", lambda: calls.append("postgres"))
    monkeypatch.setattr(p, "step", lambda text: None)
    monkeypatch.setattr(p, "read_only_system", lambda: False)
    monkeypatch.setattr(p, "install_service_units", lambda: calls.append("units"))
    monkeypatch.setattr(p, "install_network_mode_tool", lambda: calls.append("tool"))
    monkeypatch.setattr(p.subprocess, "run", lambda *a, **k: calls.append("restore") or subprocess.CompletedProcess(a, 0, "restored\n", ""))
    monkeypatch.setattr(p, "after_restore", lambda: calls.append("after"))
    args = type("A", (), {"settings": tmp_path / "backups.json", "share_secret": None, "backup": "newest",
                          "identity": tmp_path / "key"})()
    p.restore(args)
    assert calls == ["postgres", "units", "tool", "restore", "after"]
    after = src[src.index("def after_restore("):src.index("def first_boot_config(")]
    assert after.index("reverse_proxy(") < after.index('services("restart")')


def test_cloud_init_is_told_to_leave_the_hosts_file_alone(monkeypatch, tmp_path):
    """VM regression of 29 October, finding 6: cloud-init rewrote /etc/hosts at reboot and dropped the
    appliance's own name; sign-in stayed down. Where cloud-init is, it is told not to manage /etc/hosts."""
    monkeypatch.setattr(p, "CLOUD_CFG", tmp_path / "cloud.cfg.d")
    monkeypatch.setattr(p, "CLOUD_TEMPLATES", tmp_path / "templates")
    p.keep_hosts_from_cloud_init("office.local")
    assert not (tmp_path / "cloud.cfg.d").exists()  # no cloud-init: nothing written
    (tmp_path / "cloud.cfg.d").mkdir()
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "hosts.debian.tmpl").write_text("127.0.0.1 localhost\n")
    p.keep_hosts_from_cloud_init("office.local")
    p.keep_hosts_from_cloud_init("office.local")  # once only
    assert "manage_etc_hosts: false" in (tmp_path / "cloud.cfg.d" / "99-suveryn-hosts.cfg").read_text()
    # VM regression e0f2e26, finding 1: a provider's instance data won over that file; the template carries the line
    assert (tmp_path / "templates" / "hosts.debian.tmpl").read_text().count("127.0.0.1 office.local") == 1


def test_verify_finds_the_egress_unit_wherever_systemd_has_it(monkeypatch):
    """The read-only system's suveryn-egress.service is in /usr/lib/systemd/system, not /etc: verify asks
    systemd, so the outgoing-traffic check runs there too. A test machine without it: not checked."""
    asked = []

    def systemctl(argv, **k):
        asked.append(argv)
        return subprocess.CompletedProcess(argv, 0 if found else 1, b"", b"")
    monkeypatch.setattr(p.subprocess, "run", systemctl)
    monkeypatch.setattr(p, "systemd_running", lambda: True)
    found = True
    assert p.unit_installed("suveryn-egress.service") is True
    assert asked == [["systemctl", "cat", "suveryn-egress.service"]]
    found = False
    assert p.unit_installed("suveryn-egress.service") is False
    monkeypatch.setattr(p, "systemd_running", lambda: False)
    asked.clear()
    assert p.unit_installed("suveryn-egress.service") is False and asked == []
    src = (HERE / "suveryn-provision").read_text()
    part = src[src.index("def verify("):src.index("def directory_auth(")]
    assert 'if unit_installed("suveryn-egress.service"):' in part and "/etc/systemd/system/suveryn-egress" not in part


def test_verify_answers_keycloaks_two_step_page_with_its_own_app():
    """VM regression 9c97d76, finding 2: with two-step required for everyone, verify's test user was sent to set up
    an app and the check failed. The user now has an app (an OTP credential) and gives its code: RFC 6238's vectors."""
    assert p.totp("12345678901234567890", 59) == "287082"
    assert p.totp("12345678901234567890", 1111111109) == "081804"
    page = '<form id="kc-otp-login-form" class="pf" onsubmit="" action="https://x/idp/login-actions/authenticate?a=1&amp;b=2" method="post">'
    assert p.otp_form(page).group(1).endswith("a=1&amp;b=2")
    assert p.otp_form('<form id="kc-form-login" action="https://x/y">') is None
    src = (HERE / "suveryn-provision").read_text()
    part = src[src.index("def verify_sign_in("):src.index("# ---------------------------------------------------------------------------- main")]
    assert '"type": "otp"' in part and '"otp": totp(otp_secret)' in part


# ---------------------------------------------------------------------------- packs
def test_versions_are_ordered_as_numbers_where_they_are_numbers():
    assert sorted(["2026.11.2", "2026.11.10", "2026.12.1", "2026.11.1"], key=p.version_key) == \
        ["2026.11.1", "2026.11.2", "2026.11.10", "2026.12.1"]
    assert sorted(["1.4", "1.4-rc1", "1.10"], key=p.version_key) == ["1.4", "1.4-rc1", "1.10"]


@pytest.fixture
def packs_world(tmp_path, monkeypatch):
    """A fake core whose loader prints what it finds; two installed packs bundles, one of them current."""
    core = tmp_path / "core"
    (core / ".venv" / "bin").mkdir(parents=True)
    fake = core / ".venv" / "bin" / "python"
    fake.write_text("#!/bin/sh\n# the loader: one line per manifest, as python -m suveryn_playbooks prints\n"
                    "d=\"$3\"\nfor m in \"$d\"/*/*.yaml; do [ -e \"$m\" ] || continue; "
                    "echo \"playbook/$(basename $(dirname $m))/$(basename $m .yaml) 1.0: 1 facts\"; done\n")
    fake.chmod(0o755)
    bundles = tmp_path / "bundles"
    for name, version in (("be-notary", "2026.11.1"), ("be-notary", "2026.12.1"), ("be-lawyer", "2026.11.1")):
        d = bundles / "packs" / name / version
        (d / "text").mkdir(parents=True)
        (d / "manifest.json").write_text("{}")
        (d / "company-formation.yaml").write_text(f"version: {version}\n")
    packs = tmp_path / "packs"
    packs.mkdir()
    (packs / "be-notary").symlink_to("../bundles/packs/be-notary/2026.11.1")  # the installer's link: current
    monkeypatch.setattr(p, "CORE", core)
    monkeypatch.setattr(p, "BUNDLES", bundles)
    monkeypatch.setattr(p, "PACKS", packs)
    monkeypatch.setattr(p, "read_only_system", lambda: False)
    monkeypatch.setattr(p, "run", lambda *cmd, **kw: subprocess.run([str(c) for c in cmd], capture_output=True,
                                                                    text=True, check=True, cwd=kw.get("cwd")).stdout
                        if cmd[0] != "chmod" else "")
    return {"tmp": tmp_path, "packs": packs, "bundles": bundles}


def test_the_packs_directory_keeps_the_current_version_and_gives_a_new_pack_its_newest(packs_world, capsys):
    found = p.packs(None)
    packs = packs_world["packs"]
    # be-notary stays at the version the installer made current: an installed newer bundle is not a switch
    assert (packs / "be-notary").is_symlink() and (packs / "be-notary").resolve().name == "2026.11.1"
    # be-lawyer had no current version: its newest
    assert (packs / "be-lawyer").is_symlink() and (packs / "be-lawyer").resolve().name == "2026.11.1"
    assert found == ["playbook/be-lawyer/company-formation 1.0: 1 facts", "playbook/be-notary/company-formation 1.0: 1 facts"]
    out = capsys.readouterr().out
    assert "be-notary: 2026.11.1 (installed bundle, current)" in out and "be-lawyer: 2026.11.1 (installed bundle, newest; made current)" in out


def test_a_checkout_fills_the_packs_directory_on_a_test_machine_only(packs_world, monkeypatch):
    checkout = packs_world["tmp"] / "suveryn-packs"
    (checkout / "be-test" / "text").mkdir(parents=True)
    (checkout / "be-test" / "deed-intake.yaml").write_text("version: 9\n")
    (checkout / ".git").mkdir()
    (checkout / "README.md").write_text("not a pack")
    p.packs(checkout)
    packs = packs_world["packs"]
    assert (packs / "be-test").is_dir() and not (packs / "be-test").is_symlink()
    assert (packs / "be-test" / "deed-intake.yaml").read_text() == "version: 9\n"
    assert (packs / "be-notary").is_symlink()  # the bundles' packs stay
    monkeypatch.setattr(p, "read_only_system", lambda: True)
    with pytest.raises(SystemExit):
        p.packs(checkout)


def test_an_empty_packs_directory_is_fine(packs_world, capsys):
    import shutil
    shutil.rmtree(packs_world["bundles"])
    (packs_world["packs"] / "be-notary").unlink()
    assert p.packs(None) == []
    assert "no packs installed" in capsys.readouterr().out


def test_the_gateway_is_told_where_the_packs_are(monkeypatch, tmp_path):
    import inspect
    src = inspect.getsource(p.configure)
    assert '"SUVERYN_PACKS_DIR": str(PACKS)' in src and p.PACKS == Path("/var/lib/suveryn/packs")


def test_a_download_that_drops_resumes_instead_of_stopping_the_install(tmp_path, monkeypatch):
    """Pod round of aebf5bc: a connection reset 8.2 GB into the Qwen download (curl 56) stopped the whole install."""
    import hashlib
    body = b"model weights " * 1000
    calls = []

    def curl(*cmd, check=True, **_):
        argv = [str(c) for c in cmd]
        calls.append(argv)
        part = Path(argv[argv.index("-o") + 1])
        assert "--retry-all-errors" in argv and argv[argv.index("-C") + 1] == "-"  # every run resumes
        have = part.read_bytes() if part.exists() else b""
        if len(calls) < 3:  # two runs stop partway, as a reset connection does
            part.write_bytes(have + body[len(have):len(have) + 4000])
            return "curl: (56) Recv failure: Connection reset by peer"
        part.write_bytes(have + body[len(have):])
        return ""

    monkeypatch.setattr(p, "run", curl)
    monkeypatch.setattr(p, "DOWNLOAD_PAUSE_S", 0)
    dest = tmp_path / "model.gguf"
    p.download("https://example.test/model.gguf", dest, hashlib.sha256(body).hexdigest(), len(body))
    assert dest.read_bytes() == body and len(calls) == 3 and not (tmp_path / "model.gguf.part").exists()


def test_a_download_that_keeps_failing_stops_with_a_sentence_and_keeps_the_part(tmp_path, monkeypatch):
    def curl(*cmd, check=True, **_):
        part = Path(str(cmd[list(map(str, cmd)).index("-o") + 1]))
        part.write_bytes(b"partial")
        return "curl: (56) Recv failure"

    monkeypatch.setattr(p, "run", curl)
    monkeypatch.setattr(p, "DOWNLOAD_PAUSE_S", 0)
    with pytest.raises(SystemExit):
        p.download("https://example.test/model.gguf", tmp_path / "model.gguf", None, 100)
    assert (tmp_path / "model.gguf.part").read_bytes() == b"partial"  # the next run resumes it


def test_the_test_runner_waits_for_nginx_to_quit_before_anything_starts_it_again(monkeypatch):
    """Pod round of aebf5bc, finding 6: a start right after a quit reloaded the exiting nginx, and nothing served the
    site for half a minute."""
    running = iter([True, True, True, False])  # the check before quitting, then two while it finishes
    sent = []
    monkeypatch.setattr(p, "_nginx_running", lambda: next(running))
    monkeypatch.setattr(p.subprocess, "run", lambda argv, **k: sent.append(argv))
    monkeypatch.setattr(p.time, "sleep", lambda s: None)
    p.stop_nginx()
    assert sent == [["nginx", "-s", "quit"]] and next(running, "done") == "done"  # returned once it had quit


def test_the_gateway_is_told_where_references_are_handed_over_and_its_users_share_the_folders_group(monkeypatch, tmp_path):
    """suveryn-tracker#295: the gateway reads (and removes) what every tool hands over for Status, by its unit, so a
    gateway.env from before has it too; it and the web setup are members of the folder's group, made if missing."""
    unit = p.parse_unit(HERE / "systemd" / "suveryn-gateway.service")  # as systemd and the test runner read it
    assert unit["env"]["SUVERYN_REFERENCES_DIR"] == str(p.REFERENCES) == "/var/lib/suveryn/references"

    groups = {}
    ran = []

    class Group:
        def __init__(self, members):
            self.gr_mem, self.gr_gid = members, 990

    def getgrnam(name):
        if name not in groups:
            raise KeyError(name)
        return Group(groups[name])

    def run(*cmd, **kw):
        ran.append(cmd)
        if cmd[0] == "groupadd":
            groups[cmd[-1]] = []
        elif cmd[0] == "usermod":
            groups[cmd[2]].append(cmd[3])
        return ""
    monkeypatch.setattr(p.grp, "getgrnam", getgrnam)
    monkeypatch.setattr(p, "run", run)
    p.ensure_member("suveryn", p.REFERENCES_GROUP)
    p.ensure_member("suveryn-setup", p.REFERENCES_GROUP)
    p.ensure_member("suveryn", p.REFERENCES_GROUP)  # again: nothing more
    assert groups == {"suveryn-references": ["suveryn", "suveryn-setup"]}
    assert ran == [("groupadd", "--system", "suveryn-references"), ("usermod", "-aG", "suveryn-references", "suveryn"),
                   ("usermod", "-aG", "suveryn-references", "suveryn-setup")]


@pytest.mark.skipif(os.geteuid() != 0 or not shutil.which("groupadd"), reason="needs root, as provisioning runs")
def test_the_references_folder_is_made_for_real_as_the_image_makes_it(tmp_path):
    """#295: the folder made for real, in a group of the test's own (removed after): root's, setgid in the group,
    nobody else in; made twice, the same; a file written there takes the group, so the gateway can read it."""
    import grp
    import secrets
    import stat
    group = f"suvtest-refs-{secrets.token_hex(3)}"
    subprocess.run(["groupadd", "--system", group], check=True)
    try:
        folder = tmp_path / "references"
        for _ in range(2):
            p.references_folder(folder, group)
        st = folder.stat()
        assert stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o2770
        assert (st.st_uid, st.st_gid) == (0, grp.getgrnam(group).gr_gid)
        (folder / "7F3K-92QD.json").write_text("{}")
        assert (folder / "7F3K-92QD.json").stat().st_gid == grp.getgrnam(group).gr_gid
    finally:
        subprocess.run(["groupdel", group], check=False)

