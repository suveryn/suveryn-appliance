"""Where every Keycloak test must run, a skip is a failure (suveryn-tracker#223).

CI sets SUVERYN_REQUIRE_KEYCLOAK. With it, a test under keycloak/ that skips (no suveryn-core at the pinned
commit, no fontTools, no built theme, no Keycloak to start) fails with the reason it gave, and so does a
test file that skips as a whole. Without it, on a developer's machine, they skip. A skip stays green, so
where the tests must run it can't be allowed.
"""

import os

import pytest


def switch(variable: str) -> bool:
    """A switch from the environment: on or off, in any case; not set or empty: off. Any other word is an error
    (the handbook's one convention for switches)."""
    word = os.environ.get(variable, "").strip().lower()
    if word not in ("", "on", "off"):
        raise ValueError(f"{variable} is a switch: 'on' or 'off'")
    return word == "on"


REQUIRED = switch("SUVERYN_REQUIRE_KEYCLOAK")


def _reason(report) -> str:
    longrepr = report.longrepr
    return str(longrepr[2] if isinstance(longrepr, tuple) else longrepr)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if REQUIRED and report.skipped and not hasattr(report, "wasxfail"):
        report.outcome = "failed"
        report.longrepr = f"SUVERYN_REQUIRE_KEYCLOAK is on, so this may not skip. {_reason(report)}"


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    outcome = yield
    report = outcome.get_result()
    if REQUIRED and report.skipped:
        report.outcome = "failed"
        report.longrepr = f"SUVERYN_REQUIRE_KEYCLOAK is on, so this may not skip. {_reason(report)}"
