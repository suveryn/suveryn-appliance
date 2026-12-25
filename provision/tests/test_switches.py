"""One convention for switches (the handbook's decision of 25 December 2026): an environment variable a tool or a
test reads as a switch is ``on`` or ``off``. The tools are standalone scripts, so each carries the same few lines;
this test keeps the copies the same and tries one set of cases on every copy."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOLS = ["backup/suveryn-backup", "clock/suveryn-clock", "network-mode/suveryn-network-mode", "provision/suveryn-provision",
         "setup/suveryn-setup", "image/mkosi/mkosi.extra/usr/lib/suveryn/installer-ui"]
TESTS = ["keycloak/conftest.py", "keycloak/theme/tests/test_focus.py", "network-mode/tests/conftest.py",
         "reader-sandbox/tests/test_sandbox.py"]
HELPER = re.compile(r"^def switch\(.*?^    return [^\n]*\n", re.DOTALL | re.MULTILINE)
READ = re.compile(r'switch\("(SUVERYN_[A-Z_]+)"')


def helper(path: str) -> str:
    found = HELPER.search((REPO / path).read_text(encoding="utf-8"))
    assert found, f"{path} has no switch()"
    return found.group(0)


def test_every_file_that_reads_a_switch_is_listed_here():
    reads = {str(p.relative_to(REPO)) for p in REPO.rglob("*") if p.is_file() and ".git" not in p.parts
             and p.suffix in ("", ".py") and p.name != "test_switches.py" and b"def switch(" in p.read_bytes()}
    assert reads == set(TOOLS + TESTS)


def test_the_copies_are_the_same_text():
    assert len({helper(p) for p in TOOLS}) == 1 and len({helper(p) for p in TESTS}) == 1


@pytest.mark.parametrize("path", [TOOLS[0], TESTS[0]])
def test_a_switch_is_on_or_off_in_any_case_and_any_other_word_stops(path, monkeypatch):
    scope: dict = {"os": __import__("os")}
    exec(helper(path), scope)  # noqa: S102 - the repository's own few lines, the same in every copy (the test above)
    switch = scope["switch"]
    for word, on in (("on", True), (" ON ", True), ("off", False), ("Off", False)):
        monkeypatch.setenv("SUVERYN_SAMPLE", word)
        assert switch("SUVERYN_SAMPLE") is on, word
    for word in ("", "  "):
        monkeypatch.setenv("SUVERYN_SAMPLE", word)
        assert switch("SUVERYN_SAMPLE") is False
    for word in ("1", "0", "true", "false", "yes", "no"):
        monkeypatch.setenv("SUVERYN_SAMPLE", word)
        with pytest.raises((SystemExit, ValueError), match="SUVERYN_SAMPLE is a switch"):
            switch("SUVERYN_SAMPLE")


@pytest.mark.parametrize("path", TOOLS)
def test_a_tool_lists_every_switch_it_reads_and_reads_them_all_before_any_work(path):
    text = (REPO / path).read_text(encoding="utf-8")
    listed = re.search(r"^SWITCHES = \((.*?)\)$", text, re.MULTILINE)
    assert listed and set(re.findall(r'"(SUVERYN_[A-Z_]+)"', listed.group(1))) == set(READ.findall(text))
    main = text[re.search(r"^def main\(", text, re.MULTILINE).start():]
    assert "    for name in SWITCHES:\n        switch(name)\n" in main[:main.index("\n\n\n") if "\n\n\n" in main else len(main)]


CORE_MESSAGES = Path(os.environ.get("SUVERYN_CORE", REPO.parent / "suveryn-core")) / "packages" / "harness" / "src" / "suveryn_harness" / "messages.py"


@pytest.mark.parametrize("path", [p for p in TOOLS if "installer-ui" not in p])
def test_a_wrong_word_stops_a_tool_before_it_does_anything(path, tmp_path):
    # the web setup says suveryn-core's messages and won't start without them (as its own tests say): it needs a
    # suveryn-core checkout, which CI has (SUVERYN_CORE); the other tools start without one
    if path == "setup/suveryn-setup" and not CORE_MESSAGES.exists():
        pytest.skip(f"no suveryn-core checkout at {CORE_MESSAGES.parents[4]} (set SUVERYN_CORE): the web setup says core's messages")
    name = READ.findall((REPO / path).read_text(encoding="utf-8"))[0]
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "SUVERYN_CORE_MESSAGES": str(CORE_MESSAGES), name: "1"}
    r = subprocess.run([sys.executable, "-I", str(REPO / path), "--help"], env=env, capture_output=True, text=True)
    assert r.returncode != 0 and f"{name} is a switch: 'on' or 'off'" in r.stderr
