"""conftest.py: with SUVERYN_REQUIRE_KEYCLOAK a Keycloak test that skips fails; without it, it skips."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

CONFTEST = Path(__file__).resolve().parents[1] / "conftest.py"
SKIPS = {
    "test_in_the_test.py": "import pytest\n\ndef test_it():\n    pytest.skip('nothing to test against')\n",
    "test_in_a_fixture.py": "import pytest\n\n@pytest.fixture\ndef need():\n    pytest.skip('nothing to test against')\n\ndef test_it(need):\n    pass\n",
    "test_whole_file.py": "import pytest\n\npytest.importorskip('a_module_nobody_has')\n\ndef test_it():\n    pass\n",
    "test_marked.py": "import pytest\n\n@pytest.mark.skipif(True, reason='nothing to test against')\ndef test_it():\n    pass\n",
}


def run(folder: Path, required: bool) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "SUVERYN_REQUIRE_KEYCLOAK"}
    if required:
        env["SUVERYN_REQUIRE_KEYCLOAK"] = "1"
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(folder), str(folder)],
                          env=env, capture_output=True, text=True, cwd=folder)


@pytest.mark.parametrize("name", sorted(SKIPS))
def test_a_skip_fails_only_where_it_is_required(tmp_path, name):
    shutil.copy(CONFTEST, tmp_path / "conftest.py")
    (tmp_path / name).write_text(SKIPS[name])
    relaxed = run(tmp_path, required=False)
    assert relaxed.returncode in (0, 5) and "1 skipped" in relaxed.stdout, relaxed.stdout  # 5: pytest ran no test at all
    required = run(tmp_path, required=True)
    assert required.returncode != 0 and "skipped" not in required.stdout.splitlines()[-1], required.stdout
    assert "SUVERYN_REQUIRE_KEYCLOAK is set" in required.stdout


def test_a_test_that_passes_or_is_expected_to_fail_is_left_alone(tmp_path):
    shutil.copy(CONFTEST, tmp_path / "conftest.py")
    (tmp_path / "test_fine.py").write_text("import pytest\n\ndef test_passes():\n    pass\n\n@pytest.mark.xfail\ndef test_known():\n    assert False\n")
    done = run(tmp_path, required=True)
    assert done.returncode == 0 and "1 passed, 1 xfailed" in done.stdout, done.stdout
