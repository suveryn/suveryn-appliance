"""Where every Keycloak test must run, a skip is a failure (suveryn-tracker#223).

CI sets SUVERYN_REQUIRE_KEYCLOAK. With it, a test under keycloak/ that skips (no suveryn-core at the pinned
commit, no fontTools, no built theme, no Keycloak to start) fails with the reason it gave, and so does a
test file that skips as a whole. Without it, on a developer's machine, they skip as before. The tests
went unrun in CI for months because a skip stays green.
"""

import os

import pytest

REQUIRED = bool(os.environ.get("SUVERYN_REQUIRE_KEYCLOAK"))


def _reason(report) -> str:
    longrepr = report.longrepr
    return str(longrepr[2] if isinstance(longrepr, tuple) else longrepr)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if REQUIRED and report.skipped and not hasattr(report, "wasxfail"):
        report.outcome = "failed"
        report.longrepr = f"SUVERYN_REQUIRE_KEYCLOAK is set, so this may not skip. {_reason(report)}"


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    outcome = yield
    report = outcome.get_result()
    if REQUIRED and report.skipped:
        report.outcome = "failed"
        report.longrepr = f"SUVERYN_REQUIRE_KEYCLOAK is set, so this may not skip. {_reason(report)}"
