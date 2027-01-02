"""suveryn-reader-sandbox, tested from inside the sandbox (probe.py). suveryn-tracker#15.

Needs Linux, root (to create the test users and to start the wrapper as root, as the gateway does
on the dev pod) and python3-seccomp. Elsewhere the tests are skipped. Run:

    sudo python3 -m pytest reader-sandbox/tests
"""

import grp
import json
import os
import pwd
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
WRAPPER = HERE.parent / "suveryn-reader-sandbox"
PROBE = HERE / "probe.py"
USER, CALCULATOR = "suveryn-reader", "suveryn-calculator"

pytestmark = pytest.mark.skipif(sys.platform != "linux" or os.geteuid() != 0 or shutil.which("useradd") is None,
                                reason="needs Linux and root")


def switch(variable: str) -> bool:
    """A switch from the environment: on or off, in any case; not set or empty: off. Any other word is an error
    (the handbook's one convention for switches)."""
    word = os.environ.get(variable, "").strip().lower()
    if word not in ("", "on", "off"):
        raise ValueError(f"{variable} is a switch: 'on' or 'off'")
    return word == "on"


@pytest.fixture(scope="module")
def reader():
    subprocess.run(["/usr/bin/python3", "-c", "import seccomp"], check=True)  # python3-seccomp, for the system Python
    for user in (USER, CALCULATOR):
        try:
            pwd.getpwnam(user)
        except KeyError:
            subprocess.run(["useradd", "--system", "--user-group", "--no-create-home", "--shell", "/usr/sbin/nologin", user],
                           check=True)
    return pwd.getpwnam(USER)


@pytest.fixture
def base():
    """A folder the reader user can enter (pytest's own tmp_path sits under a 0700 folder)."""
    path = Path(tempfile.mkdtemp(prefix="sandbox-test-", dir="/var/tmp"))
    path.chmod(0o755)
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def dirs(base, reader):
    tmp_path = base
    work = tmp_path / "reader-work"
    work.mkdir(mode=0o700)
    os.chown(work, reader.pw_uid, reader.pw_gid)
    secret = tmp_path / "gateway.env"
    secret.write_text("SUVERYN_OIDC_CLIENT_SECRET=not-a-real-secret\n")
    secret.chmod(0o600)  # like the gateway's secrets file
    shutil.copy(PROBE, tmp_path / "probe.py")
    return tmp_path, work, secret


def sandboxed(cmd, work, user=None, env=None, timeout=60, cwd=None):
    env = {"PATH": "/usr/bin:/bin", "SUVERYN_EXTRACT_WORK_DIR": str(work), **(env or {})}
    return subprocess.run(["/usr/bin/python3", str(WRAPPER), *cmd], env=env, capture_output=True, text=True,
                          user=user, timeout=timeout, cwd=cwd)


def test_the_reader_runs_as_its_own_user_without_network_or_secrets(dirs, reader):
    tmp, work, secret = dirs
    r = sandboxed(["/usr/bin/python3", str(tmp / "probe.py"), str(secret), str(work)], work)
    assert r.returncode == 0, r.stderr
    p = json.loads(r.stdout)
    assert (p["uid"], p["euid"]) == (reader.pw_uid, reader.pw_uid) and p["groups"] in ([], [reader.pw_gid])
    assert p["no_new_privs"] == "1" and p["seccomp"] == "2" and p["core_limit"] == 0
    assert p["home"] == p["tmpdir"] == str(work) and p["umask"] == "0o77"
    assert p["inet_socket"] == p["inet6_socket"] == p["netlink_socket"] == "EACCES"  # no network
    assert p["unix_socket"] == "allowed"
    assert p["ptrace"] == p["unshare"] == p["io_uring"] == "EPERM"
    assert p["read_secret"] == "EACCES" and p["write_root"] == "EACCES" and p["setuid_root"] == "EPERM"
    assert p["write_work"] == "allowed" and stat.S_IMODE((work / "probe.txt").stat().st_mode) == 0o600


def test_child_processes_are_sandboxed_too(dirs):
    """Ghostscript and Tesseract are started by the reader: the filter and the user carry over."""
    tmp, work, secret = dirs
    inner = f"import subprocess,sys; sys.stdout.write(subprocess.run(['/usr/bin/python3','{tmp / 'probe.py'}','{secret}','{work}'],capture_output=True,text=True).stdout)"
    p = json.loads(sandboxed(["/usr/bin/python3", "-c", inner], work).stdout)
    assert p["inet_socket"] == "EACCES" and p["read_secret"] == "EACCES" and p["seccomp"] == "2"


def core_reading():
    """Core's checkout, its fixtures, and a Python with core's packages that the reader's user can reach: as on the
    appliance, where core's code runs with its own environment (/opt/suveryn/core/.venv). Here the checkout's own, or the
    Python SUVERYN_CORE_PYTHON names (CI makes one holding only what this reading imports, at the versions of core's
    lock). Without them the test skips; CI sets SUVERYN_REQUIRE_LIBREOFFICE, so it fails there rather than skip."""
    core = Path(os.environ.get("SUVERYN_CORE", HERE.parents[2] / "suveryn-core"))
    fixtures = core / "packages" / "documents" / "tests" / "fixtures"
    python = Path(os.environ.get("SUVERYN_CORE_PYTHON") or core / ".venv" / "bin" / "python")
    have = shutil.which("soffice") and (fixtures / "linked.doc").exists() and python.exists() and \
        subprocess.run([str(python), "-c", "import olefile, pydantic_settings, lxml, defusedxml"], capture_output=True).returncode == 0 and \
        subprocess.run(["/usr/bin/python3", "-c", "import uno"], capture_output=True).returncode == 0
    if not have:
        if switch("SUVERYN_REQUIRE_LIBREOFFICE"):
            pytest.fail(f"needs LibreOffice with its Python module (python3-uno), suveryn-core's fixtures ({fixtures}) "
                        f"and a Python with core's packages ({python})")
        pytest.skip("needs LibreOffice with python3-uno, a suveryn-core checkout (SUVERYN_CORE) and a Python with its packages (SUVERYN_CORE_PYTHON)")
    return core, fixtures, python


def provision():
    """suveryn-provision as a module: its test Word file is the one `verify` reads on an appliance."""
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader("provision", str(HERE.parents[1] / "provision" / "suveryn-provision"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("provision", loader))
    loader.exec_module(module)
    return module


def test_core_finds_the_sandbox_offline_reads_office_files_through_libreoffice_and_fetches_nothing(dirs):
    """suveryn-tracker#293 and #442: core's own reading of a Word file and of an old PowerPoint file, run inside the
    sandbox as the reader runs it, with no setting. Core checks the network itself (suveryn-tracker#297): the filter
    refuses every socket but local ones, so core finds every network socket refused and runs LibreOffice as it is; a name
    can't be looked up either. A Word file's article numbers come from LibreOffice over a local socket, which the filter
    lets through: core's fixtures/contract.docx reads with them. A Word file with a comment is read (LibreOffice stops on
    one without Writer's screens, libreoffice-uiconfig-writer). core's fixtures/linked.doc names a picture at
    http://127.0.0.1:8765/linked.png, which LibreOffice with a network fetches (core's test_old_office.py); here the
    server must hear nothing."""
    import http.server
    import threading
    import time
    core, fixtures, python = core_reading()
    assert b"http://127.0.0.1:8765/linked.png" in (fixtures / "linked.doc").read_bytes()  # what the test is about
    tmp, work, _ = dirs
    for name in ("linked.doc", "deck.ppt", "contract.docx"):
        shutil.copy(fixtures / name, tmp / name)
        (tmp / name).chmod(0o644)
    (tmp / "comment.docx").write_bytes(provision().test_docx())
    shutil.copy(HERE / "office_run.py", tmp / "office_run.py")
    heard = []

    class Listener(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - the standard library's name
            heard.append(self.path)
            self.send_response(404)
            self.end_headers()
        do_HEAD = do_OPTIONS = do_GET  # noqa: N815

        def log_message(self, *args):
            pass

    def read(name, kind):
        folder = work / name.replace(".", "-")
        r = sandboxed(["/bin/sh", "-c", f"mkdir {folder} && exec {python} {tmp / 'office_run.py'} {core} {tmp / name} {kind} {folder}"],
                      work, timeout=300,
                      cwd=tmp)  # the gateway's is /opt/suveryn/core, readable by the reader; LibreOffice's script enters it
        assert r.returncode == 0, r.stderr[-2000:]
        return json.loads(r.stdout.strip().splitlines()[-1])

    server = http.server.HTTPServer(("127.0.0.1", 8765), Listener)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        linked = read("linked.doc", "doc")
        assert linked["sockets_refused"] is True and linked["lines"]  # checked, not told; and read
        assert linked["lookup"] == "no_server_reached"  # not even "no such name": no resolver was reached
        assert read("deck.ppt", "ppt")["converted"] == "deck.pptx"
        time.sleep(0.5)
        assert heard == []  # the picture on the web was never fetched
        contract = read("contract.docx", "docx")
        assert {"Article 2. Price", "2.2 A late payment bears interest from the first day."} <= set(contract["lines"])
        assert read("comment.docx", "docx")["lines"] == ["Test deed of provisioning. The price is 123,456 euro."]
    finally:
        server.shutdown()
        server.server_close()
    assert not any(p for p in Path("/proc").glob("[0-9]*/cmdline") if p.exists() and str(work).encode() in p.read_bytes())  # no LibreOffice left


@pytest.fixture
def calculator(dirs):
    """The calculator's own folder, and the start of its wrapper command as provisioning writes it."""
    tmp, _, _ = dirs
    pw, folder = pwd.getpwnam(CALCULATOR), tmp / "calculator-work"
    folder.mkdir(mode=0o700)
    os.chown(folder, pw.pw_uid, pw.pw_gid)
    return folder, ["/usr/bin/python3", str(WRAPPER), "--user", CALCULATOR, "--work", str(folder)]


@pytest.mark.parametrize("started_as", [None, CALCULATOR], ids=["as root", "through sudo -u"])
def test_the_calculator_runs_as_its_own_user_in_the_same_sandbox(dirs, calculator, started_as):
    """suveryn-tracker#440. Nothing is said in its environment: sudo keeps nothing for it."""
    tmp, work, secret = dirs
    folder, wrapper = calculator
    r = subprocess.run([*wrapper, "/usr/bin/python3", str(tmp / "probe.py"), str(secret), str(folder), str(work)],
                       env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, user=started_as)
    assert r.returncode == 0, r.stderr
    p = json.loads(r.stdout)
    assert p["uid"] == p["euid"] == pwd.getpwnam(CALCULATOR).pw_uid and p["home"] == p["tmpdir"] == str(folder)
    assert p["inet_socket"] == p["inet6_socket"] == p["netlink_socket"] == "EACCES" and p["read_secret"] == "EACCES"
    assert p["seccomp"] == "2" and p["no_new_privs"] == "1" and p["write_work"] == "allowed"
    assert p["read_others"] == p["write_others"] == "EACCES"  # nor can it touch what the reader works on


def test_core_makes_a_calculation_in_the_sandbox(dirs, calculator):
    """core's own engine, as the gateway starts it (python -I libreoffice.py, the request on its input). It finds for
    itself that no network socket can be opened, and only then runs LibreOffice as it is."""
    core = Path(os.environ.get("SUVERYN_CORE", HERE.parents[2] / "suveryn-core"))
    engine = core / "packages" / "harness" / "src" / "suveryn_harness" / "libreoffice.py"
    if not (shutil.which("soffice") and engine.exists()):
        if switch("SUVERYN_REQUIRE_LIBREOFFICE"):
            pytest.fail(f"needs LibreOffice Calc and suveryn-core's calculator ({engine})")
        pytest.skip("needs LibreOffice Calc and a suveryn-core checkout (SUVERYN_CORE)")
    tmp, _, _ = dirs
    folder, wrapper = calculator
    shutil.copy(engine, tmp / "libreoffice.py")
    (tmp / "libreoffice.py").chmod(0o644)
    request = {"formulas": ["412500*12%", "SQRT(832)", "1/0"], "program": "soffice", "seconds": 60, "check_seconds": 5}
    r = subprocess.run([*wrapper, "/usr/bin/python3", "-I", str(tmp / "libreoffice.py")], env={"PATH": "/usr/bin:/bin"},
                       input=json.dumps(request), capture_output=True, text=True, timeout=120, cwd="/")
    assert r.returncode == 0, r.stderr
    price, root, none = json.loads(r.stdout)["values"]
    assert price == {"value": "49500"} and root["value"].startswith("28.844") and none == {"error": "#DIV/0!"}
    assert list(folder.iterdir()) == [] or all(not f.name.startswith("calculator-") for f in folder.iterdir())  # nothing of it is left


def test_a_reader_taken_over_by_a_bad_file_cant_touch_a_calculation(dirs, calculator):
    """A calculation under way, as the calculator's user, and what the reader's user can do to it: read or change its
    files, stop it, or reach its memory. Each is refused."""
    tmp, work, _ = dirs
    folder, wrapper = calculator
    running = subprocess.Popen([*wrapper, "/bin/sh", "-c", f"umask 022; echo 412500 > {folder}/sheet.fods; echo ready; exec sleep 60"],
                               env={"PATH": "/usr/bin:/bin"}, stdout=subprocess.PIPE, text=True)
    try:
        assert running.stdout.readline() == "ready\n"
        attack = tmp / "attack.py"
        attack.write_text("""import json, os, signal, sys
folder, pid = sys.argv[1], int(sys.argv[2])
def attempt(fn):
    try:
        fn(); return "done"
    except OSError as e:
        return type(e).__name__
print(json.dumps({"list": attempt(lambda: os.listdir(folder)), "read": attempt(lambda: open(folder + "/sheet.fods").read()),
    "change": attempt(lambda: open(folder + "/sheet.fods", "w").write("1")), "replace": attempt(lambda: os.rename(folder, folder + "-mine")),
    "stop": attempt(lambda: os.kill(pid, signal.SIGKILL)), "memory": attempt(lambda: open(f"/proc/{pid}/mem", "rb").read(1)),
    "environment": attempt(lambda: open(f"/proc/{pid}/environ").read())}))""")
        attack.chmod(0o644)
        r = sandboxed(["/usr/bin/python3", str(attack), str(folder), str(running.pid)], work)
        assert r.returncode == 0, r.stderr
        assert json.loads(r.stdout) == dict.fromkeys(["list", "read", "change", "replace", "stop", "memory", "environment"], "PermissionError")
        assert running.poll() is None and (folder / "sheet.fods").read_text() == "412500\n"
    finally:
        running.kill()
        running.wait()


def test_it_refuses_rather_than_run_unsandboxed(dirs, reader):
    tmp, work, _ = dirs
    other = "nobody"
    r = sandboxed(["/usr/bin/true"], work, user=other)  # e.g. the gateway's own user, without sudo
    assert r.returncode == 126 and "refusing to run the reader unsandboxed" in r.stderr
    r = sandboxed(["/usr/bin/true"], work, env={"SUVERYN_READER_USER": "no-such-user"})
    assert r.returncode == 126 and "no user" in r.stderr
    r = sandboxed(["/usr/bin/true"], work, env={"SUVERYN_READER_USER": "root"})
    assert r.returncode == 126 and "must not be root" in r.stderr
    # an option must be whole and known: a mistake in the setting never runs as another user, or without the sandbox
    for wrong in (["--user"], ["--user", CALCULATOR], ["--usr", CALCULATOR, "/usr/bin/true"], ["--user", "root", "--work", str(work), "/usr/bin/true"]):
        assert sandboxed(wrong, work).returncode == 126, wrong
    assert sandboxed(["--user", CALCULATOR, "--work", str(work), "/usr/bin/true"], work, user=USER).returncode == 126  # started as the reader
    r = subprocess.run(["/usr/bin/python3", str(WRAPPER), "/usr/bin/true"], env={"PATH": "/usr/bin"}, capture_output=True, text=True)
    assert r.returncode == 126 and "SUVERYN_EXTRACT_WORK_DIR" in r.stderr


def test_started_as_the_reader_user_it_stays_that_user(dirs, reader):
    """The appliance gateway isn't root: it starts the wrapper with sudo -u suveryn-reader."""
    tmp, work, secret = dirs
    r = sandboxed(["/usr/bin/python3", str(tmp / "probe.py"), str(secret), str(work)], work, user=USER)
    p = json.loads(r.stdout)
    assert p["uid"] == reader.pw_uid and p["seccomp"] == "2" and p["inet_socket"] == "EACCES"


def test_provisioning_creates_the_folders_with_the_right_owners(base, reader):
    inbox, work, calculator = base / "inbox", base / "work", base / "calculator"
    script = HERE.parent / "provision-reader.sh"
    for _ in range(2):  # idempotent
        subprocess.run(["sh", str(script), "root", str(inbox), str(work), str(calculator)], check=True, capture_output=True)
    i, w = inbox.stat(), work.stat()
    assert stat.S_IMODE(i.st_mode) == 0o2750 and grp.getgrgid(i.st_gid).gr_name == USER
    assert stat.S_IMODE(w.st_mode) == 0o700 and pwd.getpwuid(w.st_uid).pw_name == USER
    c = calculator.stat()
    assert stat.S_IMODE(c.st_mode) == 0o700 and pwd.getpwuid(c.st_uid).pw_name == CALCULATOR
