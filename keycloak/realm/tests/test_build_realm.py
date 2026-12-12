"""The production realm (suveryn-tracker#16). Run: python3 -m pytest keycloak/realm/tests

Uses suveryn-core's development realm at the commit in realm-lock.json, from SUVERYN_CORE_REPO, SUVERYN_CORE
(the checkout the other folders' tests use) or a sibling ../suveryn-core; skipped when none has that commit.
"""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import build_realm  # noqa: E402

LOCK = json.loads((HERE / "realm-lock.json").read_text())
CORE = os.environ.get("SUVERYN_CORE_REPO") or os.environ.get("SUVERYN_CORE") or str(HERE.parents[2] / "suveryn-core")
URL = "https://suveryn.office.example"
MIN = 15  # an input for the pure functions below; the built realm takes core's (test_the_password_policy_is_the_web_setups)


@pytest.fixture(scope="module")
def limits():
    """The web setup's limits (suveryn-core's setup-limits.json) at the lock's commit."""
    try:
        data, _ = build_realm.fetch_core(CORE, LOCK["commit"], LOCK["limits"]["path"])
    except subprocess.CalledProcessError:
        pytest.skip(f"no suveryn-core with commit {LOCK['commit'][:7]} at {CORE}")
    import hashlib
    assert hashlib.sha256(data).hexdigest() == LOCK["limits"]["sha256"]
    return json.loads(data)


@pytest.fixture(scope="module")
def dev():
    try:
        data, commit = build_realm.fetch_core(CORE, LOCK["commit"], LOCK["path"])
    except subprocess.CalledProcessError:
        pytest.skip(f"no suveryn-core with commit {LOCK['commit'][:7]} at {CORE}")
    import hashlib
    assert hashlib.sha256(data).hexdigest() == LOCK["sha256"]
    return json.loads(data)


def test_the_realm_is_from_the_core_the_appliance_installs():
    """Two files name suveryn-core's commit: what provisioning installs and what the realm is built from.
    Moved apart, an appliance would run one core with another's realm and password minimum (suveryn-tracker#223)."""
    installed = json.loads((HERE.parents[1] / "provision" / "versions.json").read_text())["suveryn_core"]
    assert LOCK["commit"] == installed["commit"]
    assert LOCK["repo"].removesuffix(".git") == installed["repo"].removesuffix(".git")


def build(dev, chat_secret="test-secret-not-real"):
    """The production realm, with the directory client's secret."""
    return build_realm.production_realm(dev, URL, chat_secret, "directory-secret", MIN)


def chat_client(realm):
    [c] = [c for c in realm["clients"] if c["clientId"] == "suveryn-chat"]
    return c


def test_production_settings_are_laid_over_the_development_realm(dev):
    prod = build(dev)
    assert prod["sslRequired"] == "all" and dev["sslRequired"] == "external"
    assert prod["eventsEnabled"] and prod["eventsExpiration"] == 180 * 86400
    assert prod["adminEventsEnabled"] and not prod["adminEventsDetailsEnabled"]
    assert prod["attributes"]["adminEventsExpiration"] == str(180 * 86400)
    assert (prod["loginTheme"], prod["accountTheme"], prod["emailTheme"]) == ("suveryn",) * 3
    c = chat_client(prod)
    assert c["redirectUris"] == [f"{URL}/auth/callback"] and c["baseUrl"] == f"{URL}/"
    assert c["attributes"]["post.logout.redirect.uris"] == f"{URL}/" and c["webOrigins"] == []
    assert c["secret"] == "test-secret-not-real"
    assert prod["passwordPolicy"] == f"length({MIN}) and notUsername and notEmail"
    # everything else is the development realm's: flow, roles, brute-force rules
    for key in ("bruteForceProtected", "failureFactor", "accessTokenLifespan", "roles", "scopeMappings",
                "registrationAllowed", "identityProviders", "supportedLocales"):
        assert prod[key] == dev[key], key
    for key in ("standardFlowEnabled", "implicitFlowEnabled", "directAccessGrantsEnabled", "publicClient", "fullScopeAllowed"):
        assert c[key] == chat_client(dev)[key], key


DIRECTORY = {"clientId": "suveryn-directory", "enabled": True, "protocol": "openid-connect", "publicClient": False,
             "standardFlowEnabled": False, "implicitFlowEnabled": False, "directAccessGrantsEnabled": False,
             "serviceAccountsEnabled": True, "redirectUris": [], "webOrigins": [],
             "attributes": {"pkce.code.challenge.method": "S256"}}
SERVICE_ACCOUNT = {"username": "service-account-suveryn-directory", "enabled": True,
                   "serviceAccountClientId": "suveryn-directory", "clientRoles": {"realm-management": ["view-users", "view-realm"]}}
SCOPE = {"realm-management": [{"client": "suveryn-directory", "roles": ["view-users", "view-realm"]}]}


def test_the_directory_client_gets_its_own_secret_and_may_only_view_users(dev):
    """suveryn-tracker#10, stage 2: suveryn-core's realm carries a second client, suveryn-directory,
    whose service account reads the office's accounts for a case's members. Shaped here as that
    realm has it, so the test holds whatever commit realm-lock.json points at."""
    with_dir = dev
    without = {**dev, "clients": [chat_client(dev)], "users": []}
    prod = build_realm.production_realm(with_dir, URL, "chat-secret", "directory-secret", MIN)
    chat, directory = prod["clients"]
    assert chat["secret"] == "chat-secret" and directory["secret"] == "directory-secret"
    assert directory["redirectUris"] == [] and not directory["standardFlowEnabled"]
    assert not chat["serviceAccountsEnabled"]
    with pytest.raises(SystemExit):
        build_realm.production_realm(with_dir, URL, "chat-secret", "", MIN)  # the client without a secret: refused
    # a service account with more rights, on the chat client, or a directory client that could sign in: refused
    for bad in ({"users": [{**SERVICE_ACCOUNT, "clientRoles": {"realm-management": ["manage-users"]}}]},
                {"users": [{**SERVICE_ACCOUNT, "clientRoles": {"realm-management": ["view-users", "view-realm", "manage-realm"]}}]},
                {"users": [{**SERVICE_ACCOUNT, "clientRoles": {"realm-management": ["view-users"], "account": ["manage-account"]}}]},
                {"users": [{**SERVICE_ACCOUNT, "serviceAccountClientId": "suveryn-chat"}]},
                {"clients": [{**chat_client(dev), "serviceAccountsEnabled": True}, DIRECTORY]},
                {"clients": [chat_client(dev), {**DIRECTORY, "standardFlowEnabled": True}]}):
        with pytest.raises(SystemExit):
            build_realm.production_realm({**with_dir, **bad}, URL, "chat-secret", "directory-secret", MIN)
    with pytest.raises(SystemExit, match="no suveryn-directory client"):
        build_realm.production_realm(without, URL, "chat-secret", "directory-secret", MIN)  # suveryn-core's realm always has it


def test_the_administrator_from_the_web_setup_signs_in_by_email_with_only_a_hash_in_the_file():
    import base64
    import hashlib
    u = build_realm.administrator_user("  Anne  de  Smet ", "Anne@Office.BE", "a long test password 1", MIN, salt=b"0" * 16)
    assert (u["username"], u["email"], u["firstName"], u["lastName"]) == ("anne@office.be", "anne@office.be", "Anne", "de Smet")
    # and Keycloak's default role, as every account it creates has: its own account's roles (suveryn-tracker#128)
    assert u["realmRoles"] == ["suveryn-admin", "default-roles-suveryn"] and u["enabled"] and u["emailVerified"]
    assert set(u["clientRoles"]["realm-management"]) == {"manage-users", "view-users", "query-users", "query-groups"}
    assert "a long test password 1" not in json.dumps(u)
    [c] = u["credentials"]
    secret, data = json.loads(c["secretData"]), json.loads(c["credentialData"])
    assert data == {"hashIterations": 210000, "algorithm": "pbkdf2-sha512", "additionalParameters": {}}
    expected = hashlib.pbkdf2_hmac("sha512", b"a long test password 1", b"0" * 16, 210000)
    assert base64.b64decode(secret["value"]) == expected and base64.b64decode(secret["salt"]) == b"0" * 16
    assert build_realm.administrator_user("Cher", "cher@office.be", "x" * MIN, MIN)["lastName"] == ""
    with pytest.raises(SystemExit):
        build_realm.administrator_user("Anne", "anne@office.be", "x" * (MIN - 1), MIN)


def test_the_password_policy_is_the_web_setups(dev, limits):
    """Keycloak's least password length is the one the setup screen and the setup service use: core's
    setup-limits.json at the lock's commit (suveryn-tracker#163), never weaker than the development realm's (the
    same 15 since suveryn-tracker#222)."""
    prod = build_realm.production_realm(dev, URL, "c", "d", limits["password_min"])
    assert prod["passwordPolicy"] == f"length({limits['password_min']}) and notUsername and notEmail"
    assert limits["password_min"] >= int(dev["passwordPolicy"].split("length(")[1].split(")")[0])


def test_a_production_realm_with_a_weaker_password_policy_is_refused(dev):
    prod = build(dev)
    with pytest.raises(SystemExit, match="password policy"):
        build_realm.verify({**prod, "passwordPolicy": f"length({MIN - 1}) and notUsername and notEmail"}, URL, MIN)


@pytest.mark.parametrize("change, problem", [
    (lambda r: r.update(registrationAllowed=True), "self-registration"),
    (lambda r: r.update(bruteForceProtected=False), "brute-force"),
    (lambda r: r["clients"][0].update(directAccessGrantsEnabled=True), "password grant"),
    (lambda r: r["clients"][0]["attributes"].update({"pkce.code.challenge.method": "plain"}), "PKCE"),
])
def test_a_weakened_development_realm_is_refused(dev, change, problem):
    weak = json.loads(json.dumps(dev))
    change(weak)
    with pytest.raises(SystemExit, match=problem):
        build(weak, "x")


@pytest.mark.parametrize("url", ["http://suveryn.office.example", "https://*.office.example", "https://x.example/path",
                                 "https://x.example/?a=1", "suveryn.office.example"])
def test_only_a_plain_https_url_is_accepted(url):
    with pytest.raises(SystemExit, match="--public-url"):
        build_realm.check_public_url(url)
    assert build_realm.check_public_url("https://suveryn.office.example/") == "https://suveryn.office.example"


def test_the_build_writes_private_files_with_a_fresh_secret(dev, tmp_path):
    env = {**os.environ, "SUVERYN_CORE_REPO": CORE}
    for out in ("a", "b"):
        subprocess.run([sys.executable, str(HERE / "build_realm.py"), "--public-url", URL, "--out", str(tmp_path / out)],
                       check=True, env=env, capture_output=True)
    secrets = []
    for out in ("a", "b"):
        realm, gw = tmp_path / out / "suveryn-realm.json", tmp_path / out / "gateway-oidc.env"
        assert stat.S_IMODE(realm.stat().st_mode) == stat.S_IMODE(gw.stat().st_mode) == 0o600
        values = dict(line.split("=", 1) for line in gw.read_text().splitlines())
        assert values["SUVERYN_OIDC_ISSUER"] == f"{URL}/idp/realms/suveryn" and values["SUVERYN_PUBLIC_URL"] == URL
        assert json.loads(realm.read_text())["clients"][0]["secret"] == values["SUVERYN_OIDC_CLIENT_SECRET"]
        secrets.append(values["SUVERYN_OIDC_CLIENT_SECRET"])
    assert secrets[0] != secrets[1] and len(secrets[0]) >= 40  # new for every build


def test_built_files_can_never_be_committed(tmp_path):
    """They hold the client secret: git ignores them wherever they are written in this folder."""
    for name in ("suveryn-realm.json", "gateway-oidc.env"):
        r = subprocess.run(["git", "-C", str(HERE), "check-ignore", "-q", str(HERE / name)])
        assert r.returncode == 0, name
    assert "secret" not in (HERE / "realm-lock.json").read_text()


def test_a_realm_of_another_name_is_refused_since_the_administrators_default_role_is_named_after_it(dev):
    """The web setup's administrator is given Keycloak's default role by its name, default-roles-<realm> (#128)."""
    with pytest.raises(SystemExit, match="isn't named suveryn"):
        build_realm.production_realm({**dev, "realm": "kantoor"}, URL, "c", "d", MIN)


def test_the_chat_client_may_carry_the_persons_own_manage_account_and_nothing_more(dev):
    """suveryn-tracker#128: core's realm maps account's manage-account to the chat client, so the gateway keeps a
    person's interface language on their account with their own token. That one role is accepted, and not needed (a core
    from before #128); any other role of account, or manage-account for another client, is refused."""
    with_dir = {**dev, "clients": [chat_client(dev), DIRECTORY], "users": [SERVICE_ACCOUNT]}
    chat = {"account": [{"client": "suveryn-chat", "roles": ["manage-account"]}]}
    build_realm.production_realm({**with_dir, "clientScopeMappings": {**SCOPE, **chat}}, URL, "c", "d", MIN)
    for bad in ({"account": [{"client": "suveryn-chat", "roles": ["manage-account", "view-groups"]}]},
                {"account": [{"client": "suveryn-chat", "roles": ["manage-consent"]}]},
                {"account": [{"client": "suveryn-directory", "roles": ["manage-account"]}]}):
        with pytest.raises(SystemExit, match="scope"):
            build_realm.production_realm({**with_dir, "clientScopeMappings": {**SCOPE, **bad}}, URL, "c", "d", MIN)


def test_the_directory_client_must_carry_view_users_in_its_scope_and_nothing_more(dev):
    """Pod check of 5e9a539: with fullScopeAllowed off and no scope mapping, the directory client's token
    had no roles and Keycloak refused the user list (403). A realm without the mapping is refused, and so
    is one that maps more, or maps to another client."""
    with_dir = {**dev, "clients": [chat_client(dev), DIRECTORY], "users": [SERVICE_ACCOUNT]}
    build_realm.production_realm({**with_dir, "clientScopeMappings": SCOPE}, URL, "c", "d", MIN)
    for bad in ({}, {"realm-management": [{"client": "suveryn-directory", "roles": ["view-realm"]}]},
                {"realm-management": [{"client": "suveryn-directory", "roles": ["view-users", "manage-users"]}]},
                {"realm-management": [*SCOPE["realm-management"], {"client": "suveryn-chat", "roles": ["view-users"]}]}):
        with pytest.raises(SystemExit, match="scope"):
            build_realm.production_realm({**with_dir, "clientScopeMappings": bad}, URL, "c", "d", MIN)


ADMIN_COMPOSITE = {"name": "suveryn-admin", "composite": True,
                   "composites": {"client": {"realm-management": ["manage-users", "view-users", "view-realm", "view-events", "manage-realm"]}}}


def test_only_the_administrator_role_carries_account_management_and_no_more(dev):
    """Administration › Users manages the accounts with the administrator's own token (suveryn-core,
    Decision, 28 October) and sets the office's two-step sign-in in the browser flow (manage-realm, 30 October), so
    suveryn-admin is a composite of the five realm-management roles it needs.
    More than those, a realm role inside it, or another composite role is refused."""
    realm = build_realm.production_realm({**dev, "roles": {"realm": [ADMIN_COMPOSITE]}}, URL, "c",
                                         "d", MIN)
    assert realm["roles"]["realm"] == [ADMIN_COMPOSITE]
    build_realm.production_realm({**dev, "roles": {"realm": [{"name": "suveryn-admin"}]}}, URL, "c",
                                 "d", MIN)  # a plain role, as before
    more = {"realm-management": ["manage-users", "manage-clients"]}
    for bad in ({**ADMIN_COMPOSITE, "composites": {"client": more}},
                {**ADMIN_COMPOSITE, "composites": {"realm": ["offline_access"]}},
                {**ADMIN_COMPOSITE, "composites": {"client": {"account": ["manage-account"]}}},
                {**ADMIN_COMPOSITE, "name": "office-staff"}):
        with pytest.raises(SystemExit, match="carries more than"):
            build_realm.production_realm({**dev, "roles": {"realm": [bad]}}, URL, "c",
                                         "d", MIN)


def test_the_realm_comes_from_a_checkout_without_git_when_its_hash_is_the_locks(tmp_path, dev):
    """The read-only system's /opt/suveryn/core has no git and no .git (#47): the lock's sha256 pins it."""
    (tmp_path / LOCK["path"]).parent.mkdir(parents=True)
    (tmp_path / LOCK["path"]).write_text(json.dumps(dev))
    import hashlib
    sha = hashlib.sha256((tmp_path / LOCK["path"]).read_bytes()).hexdigest()
    data, commit = build_realm.fetch_core(str(tmp_path), LOCK["commit"], LOCK["path"], sha)
    assert json.loads(data) == dev and commit == LOCK["commit"]
    with pytest.raises(SystemExit, match="sha256 differs"):
        build_realm.fetch_core(str(tmp_path), LOCK["commit"], LOCK["path"], "0" * 64)


def test_the_build_takes_both_files_from_a_checkout_without_git(tmp_path, dev, limits):
    """As provisioning builds it on the read-only system: /opt/suveryn/core has neither git nor .git (#47),
    and the lock's sha256 pins the realm and the setup's limits; Keycloak's least password length is the file's."""
    core = tmp_path / "core"
    for path in (LOCK["path"], LOCK["limits"]["path"]):
        (core / path).parent.mkdir(parents=True, exist_ok=True)
        (core / path).write_bytes(subprocess.run(["git", "-C", CORE, "show", f"{LOCK['commit']}:{path}"],
                                                 check=True, capture_output=True).stdout)
    env = {**os.environ, "SUVERYN_CORE_REPO": str(core)}
    subprocess.run([sys.executable, str(HERE / "build_realm.py"), "--public-url", URL, "--out", str(tmp_path / "out")],
                   check=True, env=env, capture_output=True)
    realm = json.loads((tmp_path / "out" / "suveryn-realm.json").read_text())
    assert realm["passwordPolicy"] == f"length({limits['password_min']}) and notUsername and notEmail"
    (core / LOCK["limits"]["path"]).write_text(json.dumps({**limits, "password_min": 20}))  # not the pinned file: refused
    r = subprocess.run([sys.executable, str(HERE / "build_realm.py"), "--public-url", URL, "--out", str(tmp_path / "out2")],
                       env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "sha256 differs" in r.stderr
    # pinned (a copy of the builder with a lock for that file): the policy follows the file, not a number of the builder's
    import hashlib
    builder = tmp_path / "builder"
    builder.mkdir()
    (builder / "build_realm.py").write_bytes((HERE / "build_realm.py").read_bytes())
    sha = hashlib.sha256((core / LOCK["limits"]["path"]).read_bytes()).hexdigest()
    (builder / "realm-lock.json").write_text(json.dumps({**LOCK, "limits": {**LOCK["limits"], "sha256": sha}}))
    subprocess.run([sys.executable, str(builder / "build_realm.py"), "--public-url", URL, "--out", str(tmp_path / "out3")],
                   check=True, env=env, capture_output=True)
    realm = json.loads((tmp_path / "out3" / "suveryn-realm.json").read_text())
    assert realm["passwordPolicy"] == "length(20) and notUsername and notEmail"
