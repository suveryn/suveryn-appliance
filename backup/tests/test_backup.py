"""suveryn-backup (tracker #33): a backup made, checked and restored against a real PostgreSQL, with a real
age recovery key. Needs PostgreSQL with pgvector (SUVERYN_TEST_PG_HOST and SUVERYN_TEST_PG_PORT: a socket
folder and port where the superuser postgres connects without a password), age and zstd; skipped without.

    SUVERYN_TEST_PG_HOST=/var/run/postgresql python3 -m pytest backup/tests
"""

import datetime as dt
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent
TOOL = HERE / "suveryn-backup"

# With a suveryn-core checkout (SUVERYN_CORE, as CI has), the tool says its codes through core's registry
# (messages/README.md); without one it writes the code as it is, and these tests hold either way.
if os.environ.get("SUVERYN_CORE"):
    os.environ.setdefault("SUVERYN_CORE_MESSAGES", str(Path(os.environ["SUVERYN_CORE"]) / "packages" / "harness" / "src" / "suveryn_harness" / "messages.py"))
PG_HOST = os.environ.get("SUVERYN_TEST_PG_HOST")
PG_PORT = os.environ.get("SUVERYN_TEST_PG_PORT", "5432")
needs = pytest.mark.skipif(not PG_HOST or not shutil.which("age") or not shutil.which("zstd") or not shutil.which("pg_dump"),
                           reason="needs SUVERYN_TEST_PG_HOST, age, zstd and PostgreSQL's client tools")


def load():
    loader = importlib.machinery.SourceFileLoader("suveryn_backup", str(TOOL))
    spec = importlib.util.spec_from_loader("suveryn_backup", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


# On a stock PostgreSQL, root reaches it over the socket only as postgres (peer authentication): as the tool does,
# through runuser (VM check of 28 October, finding 8). Over TCP (a test server), as is.
AS_POSTGRES = ["runuser", "-u", "postgres", "--"] if os.geteuid() == 0 and PG_HOST and PG_HOST.startswith("/") else []


def psql(sql: str, db: str = "postgres") -> str:
    r = subprocess.run([*AS_POSTGRES, "psql", "-qAt", "-v", "ON_ERROR_STOP=1", "-h", PG_HOST, "-p", PG_PORT, "-U", "postgres", "-d", db,
                        "-c", sql], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def appliance(tmp_path):
    """Two databases with their owners, the office's files on a fake data partition, a recovery key,
    and backup settings pointing at a folder."""
    tag = uuid.uuid4().hex[:8]
    gw_role, kc_role, gw_db, kc_db = f"t{tag}_gw", f"t{tag}_kc", f"t{tag}_suveryn", f"t{tag}_keycloak"
    for role, pw in ((gw_role, "gw-pass"), (kc_role, "kc-pass")):
        psql(f"CREATE ROLE {role} LOGIN PASSWORD '{pw}'")
    psql(f"CREATE DATABASE {gw_db} OWNER {gw_role}")
    psql(f"CREATE DATABASE {kc_db} OWNER {kc_role}")
    psql("CREATE EXTENSION vector", gw_db)
    psql(f"CREATE TABLE chunks (id int, text text, embedding vector(3)); ALTER TABLE chunks OWNER TO {gw_role};"
         "INSERT INTO chunks VALUES (1, 'Fictional passage one', '[1,2,3]'), (2, 'Fictional passage two', '[4,5,6]')", gw_db)
    psql(f"CREATE TABLE user_entity (id text, username text); ALTER TABLE user_entity OWNER TO {kc_role};"
         "INSERT INTO user_entity VALUES ('a', 'test-alice')", kc_db)
    # As root through runuser, PostgreSQL's user must reach the dumps: not inside pytest's folders, which are root's 0700.
    var = Path(tempfile.mkdtemp(prefix="suveryn-backup-test-", dir="/var/tmp")) / "var" if AS_POSTGRES else tmp_path / "var"
    if AS_POSTGRES:
        os.chmod(var.parent, 0o755)
    (var / "etc" / "tls").mkdir(parents=True)
    (var / "etc" / "gateway.env").write_text(f"SUVERYN_DATABASE_URL=postgresql://{gw_role}:gw-pass@127.0.0.1:5432/{gw_db}\n")
    (var / "etc" / "keycloak.env").write_text("KC_DB_PASSWORD=kc-pass\n")
    (var / "etc" / "tls" / "server.key").write_text("not a real key\n")
    (var / "host").mkdir()
    (var / "host" / "hostname").write_text("test-appliance\n")
    (var / "identity").mkdir()
    (var / "identity" / "sealed").write_text("never in a backup\n")
    key = tmp_path / "recovery.key"
    subprocess.run(["age-keygen", "-o", str(key)], capture_output=True, check=True)
    recipient = next(line.split(": ")[1] for line in key.read_text().splitlines() if line.startswith("# public key"))
    target = tmp_path / "usb"
    target.mkdir()
    config = tmp_path / "backups.json"
    config.write_text(json.dumps({"target": "folder", "path": str(target), "retention_days": 30, "recipient": recipient}))
    env = {**os.environ, "SUVERYN_BACKUP_TEST": "1", "SUVERYN_BACKUP_ALLOW_FOLDER": "1", "SUVERYN_BACKUP_CONFIG": str(config),
           "SUVERYN_BACKUP_VAR": str(var), "SUVERYN_BACKUP_STATE": str(var / "backup"), "SUVERYN_BACKUP_NO_SERVICES": "1",
           "SUVERYN_BACKUP_DATABASES": f"{gw_db}:{gw_role},{kc_db}:{kc_role}", "SUVERYN_BACKUP_KEYCLOAK_ROLE": kc_role,
           "SUVERYN_BACKUP_PG_USER": "root" if os.geteuid() == 0 and not AS_POSTGRES else "postgres",
           "PGHOST": PG_HOST, "PGPORT": PG_PORT, "PGUSER": "postgres"}
    yield {"env": env, "var": var, "key": key, "target": target, "config": config, "dbs": (gw_db, kc_db),
           "roles": (gw_role, kc_role), "tmp": tmp_path}
    if AS_POSTGRES:
        shutil.rmtree(var.parent, ignore_errors=True)
    for db in (gw_db, kc_db):
        psql(f"DROP DATABASE IF EXISTS {db} WITH (FORCE)")
    for role in (gw_role, kc_role):
        psql(f"DROP ROLE IF EXISTS {role}")


def tool(env, *args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(TOOL), *map(str, args)], env=env, capture_output=True, text=True)


@needs
def test_a_backup_is_made_checked_and_restored_onto_changed_databases(appliance):
    env, var, gw_db, kc_db = appliance["env"], appliance["var"], *appliance["dbs"]
    r = tool(env, "run")
    assert r.returncode == 0, r.stdout + r.stderr
    [backup] = (appliance["target"] / "suveryn-backups" / "test-appliance").glob("*.age")
    assert backup.name.startswith("suveryn-backup_test-appliance_") and not list(backup.parent.glob(".*partial"))
    raw = backup.read_bytes()
    assert raw.startswith(b"age-encryption.org/v1") and b"Fictional passage" not in raw and b"not a real key" not in raw
    status = json.loads((var / "backup" / "status.json").read_text())
    assert status["configured"] and status["last_success"]["file"] == backup.name and "last_error" not in status
    assert oct((var / "backup" / "status.json").stat().st_mode & 0o777) == "0o644"

    r = tool(env, "check", backup, "--identity", appliance["key"])
    assert r.returncode == 0 and r.stdout.startswith("usable: made "), r.stdout
    assert "files: etc, host" in r.stdout

    # The office's data changes after the backup; a replacement machine restores it.
    psql("DELETE FROM chunks", gw_db)
    psql("DELETE FROM user_entity", kc_db)
    (var / "etc" / "gateway.env").write_text("changed\n")
    psql(f"ALTER ROLE {appliance['roles'][0]} PASSWORD 'another'")
    before = psql(f"SELECT rolpassword FROM pg_authid WHERE rolname = '{appliance['roles'][0]}'")
    assert tool(env, "restore", backup, "--identity", appliance["key"]).returncode == 2  # asks for --yes
    r = tool(env, "restore", backup, "--identity", appliance["key"], "--yes")
    assert r.returncode == 0, r.stdout + r.stderr
    assert psql("SELECT text, embedding::text FROM chunks ORDER BY id", gw_db).splitlines() == [
        "Fictional passage one|[1,2,3]", "Fictional passage two|[4,5,6]"]
    assert psql("SELECT username FROM user_entity", kc_db) == "test-alice"
    assert psql(f"SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = '{gw_db}'") == appliance["roles"][0]
    assert psql("SELECT tableowner FROM pg_tables WHERE tablename = 'chunks'", gw_db) == appliance["roles"][0]
    assert "gw-pass" in (var / "etc" / "gateway.env").read_text()
    assert psql(f"SELECT rolpassword FROM pg_authid WHERE rolname = '{appliance['roles'][0]}'") != before  # set back
    assert (var / "identity" / "sealed").exists()  # never in a backup, never touched by a restore


@needs
def test_the_wrong_key_reads_nothing(appliance, tmp_path):
    env = appliance["env"]
    assert tool(env, "run").returncode == 0
    [backup] = (appliance["target"] / "suveryn-backups" / "test-appliance").glob("*.age")
    other = tmp_path / "other.key"
    subprocess.run(["age-keygen", "-o", str(other)], capture_output=True, check=True)
    r = tool(env, "check", backup, "--identity", other)
    assert r.returncode == 1 and "not usable" in r.stdout


@needs
def test_a_failed_backup_is_recorded_and_deletes_nothing(appliance):
    env = appliance["env"]
    assert tool(env, "run").returncode == 0
    ok = json.loads((appliance["var"] / "backup" / "status.json").read_text())["last_success"]
    env = {**env, "SUVERYN_BACKUP_DATABASES": "t_does_not_exist:nobody"}
    r = tool(env, "run")
    assert r.returncode == 1 and "backup failed (system.internal " in r.stdout
    status = json.loads((appliance["var"] / "backup" / "status.json").read_text())
    assert status["last_error"]["failure"]["code"] == "system.internal" and status["last_success"] == ok
    # nobody planned for it: the status has a reference and no sentence, and the journal's line has the same reference
    failure = status["last_error"]["failure"]
    assert failure["params"]["ref"] in r.stdout and set(status["last_error"]) == {"at", "failure"}
    assert len(list((appliance["target"] / "suveryn-backups" / "test-appliance").glob("*.age"))) == 1


def test_not_set_up_is_said_and_never_a_failure(tmp_path):
    (tmp_path / "backups.json").write_text(json.dumps({"target": "later"}))
    env = {**os.environ, "SUVERYN_BACKUP_TEST": "1", "SUVERYN_BACKUP_CONFIG": str(tmp_path / "backups.json"),
           "SUVERYN_BACKUP_STATE": str(tmp_path / "state")}
    r = tool(env, "run")
    assert r.returncode == 0 and "aren't set up" in r.stdout
    assert json.loads((tmp_path / "state" / "status.json").read_text())["configured"] is False


def test_old_backups_expire_but_the_newest_always_stays(tmp_path):
    b = load()
    at = dt.datetime(2026, 10, 23, 2, 30, tzinfo=dt.timezone.utc)
    for days in (0, 10, 31, 60):
        (tmp_path / f"suveryn-backup_x_{(at - dt.timedelta(days=days)).strftime('%Y%m%dT%H%M%SZ')}.tar.zst.age").write_bytes(b"x")
    (tmp_path / "someone-elses-file.age").write_bytes(b"x")
    assert len(b.expire(tmp_path, 30, at)) == 2
    assert [f["at"] for f in b.backups_in(tmp_path)] == ["2026-10-23T02:30:00Z", "2026-10-13T02:30:00Z"]
    assert (tmp_path / "someone-elses-file.age").exists()
    # only old ones left: the newest stays anyway
    for f in tmp_path.glob("suveryn-backup_*"):
        f.unlink()
    (tmp_path / "suveryn-backup_x_20250101T000000Z.tar.zst.age").write_bytes(b"x")
    assert b.expire(tmp_path, 14, at) == [] and len(b.backups_in(tmp_path)) == 1


def test_no_backup_target_in_the_settings_is_the_settings_not_a_backup_that_wasnt_found(tmp_path):
    """suveryn-tracker#162: with no target set there is nowhere to look, so nothing was "not found"."""
    (tmp_path / "backups.json").write_text(json.dumps({"target": "later"}))
    key = tmp_path / "key"
    key.write_text("AGE-SECRET-KEY-1" + "Q" * 58 + "\n")
    env = {**os.environ, "SUVERYN_BACKUP_CONFIG": str(tmp_path / "backups.json"), "SUVERYN_BACKUP_STATE": str(tmp_path / "state"),
           "SUVERYN_BACKUP_TEST": "1"}
    for args in (("find", "--json", "--identity", key), ("check", "newest", "--on-target", "--json", "--identity", key)):
        r = tool(env, *args)
        assert r.returncode == 1 and json.loads(r.stdout.strip().splitlines()[-1])["failure"]["code"] == "backup.settings_invalid", r.stdout + r.stderr


def test_the_settings_are_the_web_setups(tmp_path, monkeypatch):
    b = load()
    monkeypatch.setattr(b, "CONFIG", tmp_path / "backups.json")
    good = {"target": "usb", "disk": "usb-X_1", "retention_days": 30,
            "recipient": "age1" + "q" * 58}
    for change, code in (({"recipient": "ssh-rsa AAAA"}, "backup.settings_invalid"), ({"retention_days": 7}, "backup.settings_invalid"),
                         ({"target": "cloud"}, "backup.settings_invalid"), ({"target": "folder", "path": "/tmp"}, "backup.settings_invalid")):
        (tmp_path / "backups.json").write_text(json.dumps({**good, **change}))
        with pytest.raises(b.Failed) as e:
            b.settings()
        assert e.value.code == code
    (tmp_path / "backups.json").write_text(json.dumps(good))
    assert b.settings()["disk"] == "usb-X_1"


@needs
def test_a_restore_that_fails_leaves_the_live_database_as_it_was(appliance):
    """VM check of #33: the restore dropped the database before it knew it could restore it."""
    env, gw_db = appliance["env"], appliance["dbs"][0]
    assert tool(env, "run").returncode == 0
    [backup] = (appliance["target"] / "suveryn-backups" / "test-appliance").glob("*.age")
    psql("INSERT INTO chunks VALUES (3, 'Fictional passage three', '[7,8,9]')", gw_db)
    # The second database can't be restored: its owner is gone (renamed), after the first was restored aside.
    kc_role = appliance["roles"][1]
    psql(f"ALTER ROLE {kc_role} RENAME TO {kc_role}_away")
    try:
        r = tool(env, "restore", backup, "--identity", appliance["key"], "--yes")
    finally:
        psql(f"ALTER ROLE {kc_role}_away RENAME TO {kc_role}")
    assert r.returncode == 1 and "restore failed (system.internal " in r.stdout
    assert psql("SELECT count(*) FROM chunks", gw_db) == "3"  # the live database untouched
    assert psql("SELECT count(*) FROM pg_database WHERE datname LIKE '%\\_restoring'") == "0"  # nothing left aside


@needs
def test_the_dumps_and_the_folders_are_as_backed_up_whatever_the_umask(appliance):
    """A restore by hand runs under the shell's umask; 077 made the dumps unreadable to PostgreSQL (#33) and the
    office's folders root's alone (suveryn-tracker#341). The folders come back with the modes they were backed up with,
    less group and other write."""
    env, var = appliance["env"], appliance["var"]
    modes = {var / "etc": 0o755, var / "etc" / "tls": 0o750, var / "host": 0o775}
    for folder, mode in modes.items():
        os.chmod(folder, mode)
    assert tool(env, "run").returncode == 0
    for folder in modes:
        os.chmod(folder, 0o700)  # changed since: the restore puts back what the backup holds
    [backup] = (appliance["target"] / "suveryn-backups" / "test-appliance").glob("*.age")
    r = subprocess.run(["sh", "-c", f'umask 077 && exec "{sys.executable}" "{TOOL}" restore "{backup}" --identity "{appliance["key"]}" --yes'],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    restored = {folder: oct(folder.stat().st_mode & 0o777) for folder in modes}
    assert restored == {var / "etc": "0o755", var / "etc" / "tls": "0o750", var / "host": "0o755"}  # 775 less group write


def test_a_failed_share_mount_leaves_no_password_behind(tmp_path, monkeypatch):
    b = load()
    secret = tmp_path / "secret"
    secret.write_text("not-a-real-password\n")
    monkeypatch.setattr(b, "SHARE_SECRET", secret)
    monkeypatch.setattr(b, "MOUNT", tmp_path / "mnt")
    made = []
    real_mkstemp = b.tempfile.mkstemp

    def mkstemp(prefix, dir):
        fd, path = real_mkstemp(prefix=prefix, dir=tmp_path)
        made.append(Path(path))
        return fd, path
    monkeypatch.setattr(b.tempfile, "mkstemp", mkstemp)

    def refuse(step, cmd, **kw):
        raise b.Failed(step, "mount failed: mount error(13): Permission denied")
    monkeypatch.setattr(b, "run", refuse)
    s = {"target": "share", "protocol": "smb", "address": "//10.0.0.2/backups", "user": "bk"}
    with pytest.raises(b.Failed):
        with b.Target(s):
            pass
    assert made and not any(p.exists() for p in made)


def test_ages_message_is_its_own_without_the_prefix_or_the_bug_report_line():
    b = load()
    raw = (b"age: error: no identity matched any of the recipients\n"
           b"age: report unexpected or unhelpful errors at https://filippo.io/age/report\n")
    assert b.age_error(raw) == "no identity matched any of the recipients"


@needs
def test_the_newest_backup_on_a_target_is_checked_and_restored_by_settings_given(appliance, tmp_path):
    """#56: a replacement machine has only where the backups are and the key, not the office's settings."""
    env = appliance["env"]
    assert tool(env, "run").returncode == 0
    given = tmp_path / "restore-settings.json"
    given.write_text(json.dumps({"target": "folder", "path": str(appliance["target"])}))  # no recipient, no retention
    env = {**env, "SUVERYN_BACKUP_CONFIG": str(tmp_path / "none.json")}
    r = tool(env, "--settings", given, "check", "newest", "--on-target", "--json", "--identity", appliance["key"])
    out = json.loads(r.stdout)
    assert r.returncode == 0 and out["usable"] and out["appliance"] == "test-appliance" and out["file"].startswith("suveryn-backup_")
    r = tool(env, "--settings", given, "check", "newest", "--on-target", "--json", "--identity", appliance["tmp"] / "recovery.key.missing")
    # no key file: no key in it, as for a named backup (unpack); it was "the key opens none" (suveryn-tracker#165)
    assert r.returncode == 1 and json.loads(r.stdout)["failure"]["code"] == "backup.not_a_key"
    psql("DELETE FROM chunks", appliance["dbs"][0])
    r = tool(env, "--settings", given, "restore", "newest", "--on-target", "--yes", "--identity", appliance["key"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert psql("SELECT count(*) FROM chunks", appliance["dbs"][0]) == "2"
    r = tool(env, "--settings", given, "check", "suveryn-backup_x_20990101T000000Z.tar.zst.age", "--on-target", "--json",
             "--identity", appliance["key"])
    assert r.returncode == 1 and json.loads(r.stdout)["failure"]["code"] == "backup.not_found"


@needs
def test_a_replacement_with_a_name_of_its_own_finds_the_offices_backups(appliance, tmp_path):
    """VM check of #57: the replacement looked only under its own name and said "there is no backup on the
    target". It looks under every appliance's name, takes the newest, and never follows a link."""
    env, var = appliance["env"], appliance["var"]
    assert tool(env, "run").returncode == 0
    (var / "host" / "hostname").write_text("suveryn-4f2a\n")  # the replacement, before the restore names it
    given = tmp_path / "restore-settings.json"
    given.write_text(json.dumps({"target": "folder", "path": str(appliance["target"])}))
    env = {**env, "SUVERYN_BACKUP_CONFIG": str(tmp_path / "none.json")}
    r = tool(env, "--settings", given, "check", "newest", "--on-target", "--json", "--identity", appliance["key"])
    out = json.loads(r.stdout)
    assert r.returncode == 0 and out["usable"] and out["appliance"] == "test-appliance", r.stdout
    # an older appliance's backup, and a link to somewhere else, are passed over
    older = appliance["target"] / "suveryn-backups" / "old-appliance"
    older.mkdir()
    newest = out["file"]
    shutil.copy(appliance["target"] / "suveryn-backups" / "test-appliance" / newest,
                older / "suveryn-backup_old-appliance_20200101T000000Z.tar.zst.age")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    shutil.copy(older / "suveryn-backup_old-appliance_20200101T000000Z.tar.zst.age",
                elsewhere / "suveryn-backup_linked_20990101T000000Z.tar.zst.age")
    (appliance["target"] / "suveryn-backups" / "linked").symlink_to(elsewhere)
    r = tool(env, "--settings", given, "check", "newest", "--on-target", "--json", "--identity", appliance["key"])
    assert json.loads(r.stdout)["file"] == newest
    r = tool(env, "--settings", given, "check", "suveryn-backup_old-appliance_20200101T000000Z.tar.zst.age", "--on-target",
             "--json", "--identity", appliance["key"])
    assert r.returncode == 0 and json.loads(r.stdout)["usable"], r.stdout  # an older one, by name, under its own folder
    r = tool(env, "--settings", given, "check", "suveryn-backup_linked_20990101T000000Z.tar.zst.age", "--on-target", "--json",
             "--identity", appliance["key"])
    assert r.returncode == 1 and json.loads(r.stdout)["failure"]["code"] == "backup.not_found"
    psql("DELETE FROM chunks", appliance["dbs"][0])
    r = tool(env, "--settings", given, "restore", "newest", "--on-target", "--yes", "--identity", appliance["key"])
    assert r.returncode == 0 and psql("SELECT count(*) FROM chunks", appliance["dbs"][0]) == "2", r.stdout


# ---------------------------------------------------------------------------- a backup someone else made
# Anyone with the office's public key can make a file the recovery key opens (the audit of 25 October
# 2026, findings 2 and 8). Restoring must act only on what this appliance expects, and change the live
# system all at once or not at all.
import tarfile  # noqa: E402


def remade(appliance, backup: Path, change) -> Path:
    """The backup decrypted, unpacked, changed by ``change(folder, manifest)`` (which returns the manifest
    to write), packed and encrypted again for the office's public key: what someone with that key can make."""
    tmp = appliance["tmp"] / f"remade-{uuid.uuid4().hex[:6]}"
    tmp.mkdir()
    plain = subprocess.run(f'age -d -i "{appliance["key"]}" "{backup}" | zstd -q -d -c', shell=True, capture_output=True, check=True).stdout
    tar_path = tmp / "in.tar"
    tar_path.write_bytes(plain)
    folder = tmp / "x"
    with tarfile.open(tar_path) as t:
        t.extractall(folder, filter="data")
    manifest = change(folder, json.loads((folder / "manifest.json").read_text()))
    (folder / "manifest.json").write_text(json.dumps(manifest))
    out_tar = tmp / "out.tar"
    with tarfile.open(out_tar, "w", format=tarfile.PAX_FORMAT) as t:
        t.add(folder / "manifest.json", arcname="manifest.json")
        for p in sorted(folder.iterdir()):
            if p.name != "manifest.json":
                t.add(p, arcname=p.name)
    recipient = json.loads(appliance["config"].read_text())["recipient"]
    out = appliance["target"] / f"crafted-{uuid.uuid4().hex[:6]}.tar.zst.age"
    subprocess.run(f'zstd -q -c "{out_tar}" | age -r {recipient} -o "{out}"', shell=True, check=True)
    return out


def first_backup(appliance) -> Path:
    assert tool(appliance["env"], "run").returncode == 0
    return next((appliance["target"] / "suveryn-backups" / "test-appliance").glob("*.age"))


@needs
@pytest.mark.parametrize("change, says", [
    (lambda d, m: {**m, "files": ["../../outside"]}, "folders this appliance doesn't back up"),
    (lambda d, m: {**m, "files": ["etc", "etc"]}, "folders this appliance doesn't back up"),
    (lambda d, m: {**m, "databases": {**m["databases"], 'x"; DROP DATABASE postgres; --': "postgres"}}, "databases aren't this appliance's"),
    (lambda d, m: {**m, "databases": {}}, "databases aren't this appliance's"),
    (lambda d, m: {**m, "appliance": "evil; rm -rf /"}, "name or date"),
    (lambda d, m: {**m, "created": "yesterday"}, "name or date"),
    (lambda d, m: [m], "manifest isn't readable"),
    (lambda d, m: {**m, "postgresql": "18; DROP"}, "PostgreSQL version isn't one"),
    (lambda d, m: {**m, "postgresql": True}, "PostgreSQL version isn't one"),
])
def test_a_manifest_that_isnt_this_appliances_is_refused_before_anything_changes(appliance, change, says):
    env, var, gw_db = appliance["env"], appliance["var"], appliance["dbs"][0]
    crafted = remade(appliance, first_backup(appliance), change)
    outside = appliance["tmp"] / "outside"
    outside.mkdir()
    (outside / "keep").write_text("never touched\n")
    psql("INSERT INTO chunks VALUES (3, 'Fictional passage three', '[7,8,9]')", gw_db)
    r = tool(env, "check", crafted, "--identity", appliance["key"])
    assert r.returncode == 1 and says in r.stdout, r.stdout
    r = tool(env, "restore", crafted, "--identity", appliance["key"], "--yes")
    assert r.returncode == 1 and "restore failed (backup.damaged)" in r.stdout and says in r.stdout, r.stdout
    assert (outside / "keep").exists() and (var / "etc" / "gateway.env").exists()
    assert psql("SELECT count(*) FROM chunks", gw_db) == "3"


@needs
def test_a_backup_records_its_postgresql_and_one_from_a_newer_postgresql_is_refused(appliance):
    """#57: 24.04's PostgreSQL 16, 26.04's 18. A dump restores into the same or a newer version only."""
    env, gw_db = appliance["env"], appliance["dbs"][0]
    backup = first_backup(appliance)
    here = int(psql("SHOW server_version_num")) // 10000
    plain = subprocess.run(f'age -d -i "{appliance["key"]}" "{backup}" | zstd -q -d -c | tar -xOf - manifest.json',
                           shell=True, capture_output=True, check=True).stdout
    assert json.loads(plain)["postgresql"] == here
    newer = remade(appliance, backup, lambda d, m: {**m, "postgresql": here + 2})
    psql("INSERT INTO chunks VALUES (3, 'Fictional passage three', '[7,8,9]')", gw_db)
    r = tool(env, "check", newer, "--identity", appliance["key"])
    assert r.returncode == 1 and f"made with PostgreSQL {here + 2}, newer than this appliance's {here}" in r.stdout, r.stdout
    r = tool(env, "restore", newer, "--identity", appliance["key"], "--yes")
    assert r.returncode == 1 and "restore failed (backup.version_too_new)" in r.stdout, r.stdout
    assert psql("SELECT count(*) FROM chunks", gw_db) == "3"
    # Made before #57 (no version: PostgreSQL 16), or with an older version: restored.
    older = remade(appliance, backup, lambda d, m: {k: v for k, v in m.items() if k != "postgresql"})
    r = tool(env, "restore", older, "--identity", appliance["key"], "--yes")
    assert r.returncode == 0, r.stdout + r.stderr
    assert psql("SELECT count(*) FROM chunks", gw_db) == "2"


@needs
@pytest.mark.parametrize("change", [
    lambda d, m: ((d / "evil.sh").write_text("#!/bin/sh\n"), m)[1],                     # something else in the archive
    lambda d, m: ((d / "files" / "identity").mkdir(), m)[1],                            # a folder that isn't backed up
    lambda d, m: ((d / "db" / "other.dump").write_text("x"), m)[1],                     # another database's dump
    lambda d, m: (os.replace(d / "db" / f"{next(iter(m['databases']))}.dump", d / "dump"),
                  os.symlink("../dump", d / "db" / f"{next(iter(m['databases']))}.dump"), m)[2],  # a dump that is a link
])
def test_an_archive_holding_anything_else_is_refused(appliance, change):
    crafted = remade(appliance, first_backup(appliance), change)
    r = tool(appliance["env"], "restore", crafted, "--identity", appliance["key"], "--yes")
    assert r.returncode == 1 and "restore failed (backup.damaged)" in r.stdout and "unexpected entry" in r.stdout, r.stdout


@needs
def test_the_databases_are_swapped_all_at_once_or_not_at_all(appliance):
    """Finding 8: the live databases were replaced one after the other, so a failure after the first left a
    mix. Now one transaction renames them all; here it fails after the first rename."""
    env, var, (gw_db, kc_db) = appliance["env"], appliance["var"], appliance["dbs"]
    backup = first_backup(appliance)
    psql("INSERT INTO chunks VALUES (3, 'Fictional passage three', '[7,8,9]')", gw_db)
    (var / "etc" / "gateway.env").write_text("changed after the backup\n")
    r = tool({**env, "SUVERYN_BACKUP_TEST_FAIL_SWAP": "1"}, "restore", backup, "--identity", appliance["key"], "--yes")
    assert r.returncode == 1 and "swapping in the restored databases failed; nothing on this appliance was changed" in r.stdout, r.stdout
    assert psql("SELECT count(*) FROM chunks", gw_db) == "3"  # the first database wasn't swapped either
    assert psql("SELECT count(*) FROM pg_database WHERE datname LIKE '%\\_restoring' OR datname LIKE '%\\_replaced'") == "0"
    assert (var / "etc" / "gateway.env").read_text() == "changed after the backup\n"  # nor the folders
    assert not list(var.glob("*.restoring"))
    # A session left open on a live database doesn't stop the swap (as dropdb --force didn't).
    holder = subprocess.Popen(["psql", "-qAt", "-h", PG_HOST, "-p", PG_PORT, "-U", "postgres", "-d", kc_db, "-c", "SELECT pg_sleep(60)"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        r = tool(env, "restore", backup, "--identity", appliance["key"], "--yes")
    finally:
        holder.kill()
        holder.wait()
    assert r.returncode == 0, r.stdout + r.stderr
    assert psql("SELECT count(*) FROM chunks", gw_db) == "2" and "gw-pass" in (var / "etc" / "gateway.env").read_text()
    assert not list(var.glob("*.replaced")) and not list(var.glob("*.restoring"))


@needs
@pytest.mark.parametrize("fail, says", [
    ({"SUVERYN_BACKUP_TEST_FAIL_FOLDER": "etc"}, "putting the restored etc folder in place failed"),    # the first folder
    ({"SUVERYN_BACKUP_TEST_FAIL_FOLDER": "host"}, "putting the restored host folder in place failed"),  # after etc was swapped
    ({"SUVERYN_BACKUP_TEST_FAIL_ROLES": "1"}, "setting the roles' passwords failed"),                   # every folder in place
])
def test_a_failure_after_the_databases_were_swapped_puts_everything_back(appliance, fail, says):
    """Audit of 25 October 2026, finding 2: the folders were replaced after the databases' transaction had
    committed, so a failure there left restored databases beside old settings (and an unexpected error
    left the services stopped). Now the old folders and databases are kept until every step has worked."""
    env, var, (gw_db, kc_db), (gw_role, _) = appliance["env"], appliance["var"], appliance["dbs"], appliance["roles"]
    backup = first_backup(appliance)
    psql("INSERT INTO chunks VALUES (3, 'Fictional passage three', '[7,8,9]')", gw_db)
    (var / "etc" / "gateway.env").write_text("changed after the backup\n")
    (var / "host" / "hostname").write_text("renamed-after-the-backup\n")
    password = psql(f"SELECT rolpassword FROM pg_authid WHERE rolname = '{gw_role}'")
    r = tool({**env, **fail}, "restore", backup, "--identity", appliance["key"], "--yes")
    assert r.returncode == 1 and says in r.stdout and r.stdout.rstrip().endswith("the appliance was put back as it was"), r.stdout
    assert psql("SELECT count(*) FROM chunks", gw_db) == "3" and psql("SELECT count(*) FROM user_entity", kc_db) == "1"
    assert (var / "etc" / "gateway.env").read_text() == "changed after the backup\n"
    assert (var / "host" / "hostname").read_text() == "renamed-after-the-backup\n"
    assert psql(f"SELECT rolpassword FROM pg_authid WHERE rolname = '{gw_role}'") == password
    names = ", ".join(f"'{db}{s}'" for db in (gw_db, kc_db) for s in ("_restoring", "_replaced"))
    assert psql(f"SELECT count(*) FROM pg_database WHERE datname IN ({names})") == "0"
    assert not list(var.glob("*.restoring")) and not list(var.glob("*.replaced"))
    # and a restore without the failure still works afterwards
    assert tool(env, "restore", backup, "--identity", appliance["key"], "--yes").returncode == 0
    assert psql("SELECT count(*) FROM chunks", gw_db) == "2" and "gw-pass" in (var / "etc" / "gateway.env").read_text()


class Zeros:
    """A file of ``size`` zero bytes that is never written anywhere: a backup that packs small."""

    def __init__(self, size):
        self.left = size

    def read(self, n=-1):
        n = self.left if n < 0 else min(n, self.left)
        self.left -= n
        return b"\0" * n


def crafted(appliance, entries, manifest: dict | None = None) -> Path:
    """A backup made by hand for the office's public key: the first backup's manifest (with ``manifest``'s
    keys laid over it) and dumps, then ``entries`` (name, size) of zeros, streamed through zstd and age."""
    import tarfile
    good = first_backup(appliance)
    plain = subprocess.run(f'age -d -i "{appliance["key"]}" "{good}" | zstd -q -d -c', shell=True, capture_output=True, check=True).stdout
    recipient = json.loads(appliance["config"].read_text())["recipient"]
    out = appliance["target"] / f"crafted-{uuid.uuid4().hex[:6]}.tar.zst.age"
    with open(out, "wb") as f:
        age = subprocess.Popen(["age", "-r", recipient], stdin=subprocess.PIPE, stdout=f)
        zstd = subprocess.Popen(["zstd", "-q", "-c"], stdin=subprocess.PIPE, stdout=age.stdin)
        age.stdin.close()
        with tarfile.open(fileobj=zstd.stdin, mode="w|", format=tarfile.PAX_FORMAT) as tar:
            import io
            with tarfile.open(fileobj=io.BytesIO(plain)) as src:
                for m in src.getmembers():
                    if m.name == "manifest.json" and manifest:
                        data = json.dumps({**json.load(src.extractfile(m)), **manifest}).encode()
                        m.size = len(data)
                        tar.addfile(m, io.BytesIO(data))
                        continue
                    tar.addfile(m, src.extractfile(m) if m.isfile() else None)
            for name, size in entries:
                info = tarfile.TarInfo(name)
                info.size = size
                tar.addfile(info, Zeros(size))
        zstd.stdin.close()
        assert zstd.wait() == 0 and age.wait() == 0
    return out


@needs
def test_a_backup_made_by_a_newer_suveryn_is_said_so_even_with_parts_this_appliance_doesnt_know(appliance):
    """A newer format will add parts: the manifest, written first, says it before they are met (#164)."""
    env = appliance["env"]
    fmt = load().FORMAT + 1
    backup = crafted(appliance, [("db/tomorrow.dump", 10)], manifest={"format": fmt})
    r = tool(env, "check", backup, "--identity", appliance["key"])
    assert r.returncode == 1 and "backup.version_too_new" in r.stdout, r.stdout
    backup = crafted(appliance, [("db/tomorrow.dump", 10)])  # today's format with a part it doesn't have: damaged
    r = tool(env, "check", backup, "--identity", appliance["key"])
    assert r.returncode == 1 and "backup.damaged" in r.stdout, r.stdout


@needs
@pytest.mark.parametrize("entries, extra_env, says", [
    ([(f"files/etc/n{i}", 0) for i in range(10_001)], {}, "more than 10000 entries"),
    ([("files/etc/big", 257 * 2**20)], {}, "folders are larger than 256 MiB"),
    ([], {"SUVERYN_BACKUP_TEST_UNPACK_BUDGET": "1000"}, "more than this appliance has room for"),
])
def test_a_backup_that_unpacks_to_too_much_is_refused_before_it_fills_the_disk(appliance, entries, extra_env, says):
    """Audit of 25 October 2026, finding 3: anyone with the public key can make a backup that packs small
    and unpacks huge. Unpacking stops at the bounds, nothing is changed, and nothing is left behind."""
    env, var, gw_db = appliance["env"], appliance["var"], appliance["dbs"][0]
    backup = crafted(appliance, entries)
    assert backup.stat().st_size < 4 * 2**20  # it packs small
    psql("INSERT INTO chunks VALUES (3, 'Fictional passage three', '[7,8,9]')", gw_db)
    env = {**env, **extra_env}
    r = tool(env, "check", backup, "--identity", appliance["key"])
    assert r.returncode == 1 and says in r.stdout, r.stdout
    r = tool(env, "restore", backup, "--identity", appliance["key"], "--yes")
    assert r.returncode == 1 and "restore failed (backup.too_large)" in r.stdout and says in r.stdout, r.stdout
    assert psql("SELECT count(*) FROM chunks", gw_db) == "3"
    assert not [p for p in (var / "backup").iterdir() if p.name.startswith(("restore-", "check-"))]


@needs
def test_with_several_appliances_on_one_target_the_key_says_whose_backups_to_restore(appliance, tmp_path):
    """An office with two appliances backing up to the same share: the replacement for the first must restore
    the first's backups, even when the second's are newer. Each appliance has its own recovery key, and a
    backup is only offered when the key given opens it."""
    env, var = appliance["env"], appliance["var"]
    assert tool(env, "run").returncode == 0  # test-appliance, the office's recovery key
    other_key = tmp_path / "other.key"
    subprocess.run(["age-keygen", "-o", str(other_key)], capture_output=True, check=True)
    other = next(line.split(": ")[1] for line in other_key.read_text().splitlines() if line.startswith("# public key"))
    config = json.loads(appliance["config"].read_text())
    other_config = tmp_path / "other.json"
    other_config.write_text(json.dumps({**config, "recipient": other}))
    (var / "host" / "hostname").write_text("notary-02\n")
    import time
    time.sleep(1.1)  # a newer backup, by the second
    assert tool({**env, "SUVERYN_BACKUP_CONFIG": str(other_config)}, "run").returncode == 0
    (var / "host" / "hostname").write_text("suveryn-4f2a\n")  # the replacement for test-appliance
    given = tmp_path / "restore-settings.json"
    given.write_text(json.dumps({"target": "folder", "path": str(appliance["target"])}))
    env = {**env, "SUVERYN_BACKUP_CONFIG": str(tmp_path / "none.json")}

    r = tool(env, "--settings", given, "find", "--json", "--identity", appliance["key"])
    found = json.loads(r.stdout)
    assert r.returncode == 0 and [b["appliance"] for b in found["backups"]] == ["test-appliance"], r.stdout
    r = tool(env, "--settings", given, "find", "--json", "--identity", other_key)
    assert [b["appliance"] for b in json.loads(r.stdout)["backups"]] == ["notary-02"]
    r = tool(env, "--settings", given, "check", "newest", "--on-target", "--json", "--identity", appliance["key"])
    assert json.loads(r.stdout)["appliance"] == "test-appliance", r.stdout  # not the newer notary-02
    # notary-02's backup by name, with test-appliance's key: not offered
    r = tool(env, "--settings", given, "check", json.loads(tool(env, "--settings", given, "find", "--json", "--identity",
             other_key).stdout)["backups"][0]["file"], "--on-target", "--json", "--identity", appliance["key"])
    assert r.returncode == 1 and json.loads(r.stdout)["failure"]["code"] == "backup.not_found"
    # a key that opens none of them
    stranger = tmp_path / "stranger.key"
    subprocess.run(["age-keygen", "-o", str(stranger)], capture_output=True, check=True)
    r = tool(env, "--settings", given, "find", "--json", "--identity", stranger)
    assert r.returncode == 1 and json.loads(r.stdout)["failure"]["code"] == "backup.key_mismatch"
    r = tool(env, "--settings", given, "check", "newest", "--on-target", "--json", "--identity", stranger)
    assert r.returncode == 1 and json.loads(r.stdout)["failure"]["code"] == "backup.key_mismatch"


@needs
def test_a_replacement_whose_only_backup_is_damaged_is_told_so_not_that_its_key_is_wrong(appliance, tmp_path):
    """On a replacement machine the key is tried on every backup on the target. A backup age can't read at all
    (its header, or its first part) once counted as another appliance's, so the office was told its key opens
    none and went looking for another key while its backup was broken (suveryn-tracker#165)."""
    env, var = appliance["env"], appliance["var"]
    backup = first_backup(appliance)  # the only backup on the target
    data = backup.read_bytes()
    (var / "host" / "hostname").write_text("suveryn-4f2a\n")  # the replacement
    given = tmp_path / "restore-settings.json"
    given.write_text(json.dumps({"target": "folder", "path": str(appliance["target"])}))
    env = {**env, "SUVERYN_BACKUP_CONFIG": str(tmp_path / "none.json")}

    def answer(*args, key=appliance["key"]):
        r = tool(env, "--settings", given, *args, "--json", "--identity", key)
        return r.returncode, json.loads(r.stdout.strip().splitlines()[-1])["failure"]["code"]

    header = data.index(b"\n--- ")
    payload = data.index(b"\n", header + 1) + 1
    for where, at in (("its first line", 5), ("its header's last line", header + 10), ("its first part", payload + 100)):
        broken = bytearray(data)
        broken[at] ^= 0xFF
        backup.write_bytes(bytes(broken))
        assert answer("find") == (1, "backup.damaged"), where
        assert answer("check", "newest", "--on-target") == (1, "backup.damaged"), where
        r = tool(env, "--settings", given, "restore", "newest", "--on-target", "--yes", "--identity", appliance["key"])
        assert r.returncode == 1 and "backup.damaged" in r.stdout + r.stderr, (where, r.stdout, r.stderr)
    # the backup whole again: the right key opens it, another key is still the wrong key, and a file that holds
    # no key says so (age refuses every backup for it, which would otherwise read as damage)
    backup.write_bytes(data)
    r = tool(env, "--settings", given, "find", "--json", "--identity", appliance["key"])
    assert r.returncode == 0 and len(json.loads(r.stdout)["backups"]) == 1, r.stdout
    stranger = tmp_path / "stranger.key"
    subprocess.run(["age-keygen", "-o", str(stranger)], capture_output=True, check=True)
    assert answer("find", key=stranger) == (1, "backup.key_mismatch")
    not_a_key = tmp_path / "not-a-key.txt"
    not_a_key.write_text("a shopping list\n")
    assert answer("find", key=not_a_key) == (1, "backup.not_a_key")
    assert answer("check", "newest", "--on-target", key=not_a_key) == (1, "backup.not_a_key")


@needs
def test_find_names_the_backups_it_cant_read_in_the_keys_own_folder(appliance, tmp_path):
    """suveryn-tracker#166: a newest backup age can't read at all was left out of what ``find`` gives without a
    word, and a restore took the older one. ``find`` now names it under ``damaged``, so the web setup can say
    so; one age can't read in another appliance's folder isn't named (it isn't this key's, as far as is known)."""
    import time
    env, var = appliance["env"], appliance["var"]
    assert tool(env, "run").returncode == 0
    time.sleep(1.1)  # a newer backup, by the second
    assert tool(env, "run").returncode == 0
    folder = appliance["target"] / "suveryn-backups" / "test-appliance"
    older, newest = sorted(folder.glob("*.age"))
    data = bytearray(newest.read_bytes())
    data[5] ^= 0xFF  # its first line: age can't read it at all
    newest.write_bytes(bytes(data))
    other = appliance["target"] / "suveryn-backups" / "notary-02"
    other.mkdir()
    (other / newest.name.replace("test-appliance", "notary-02")).write_bytes(bytes(data))
    given = tmp_path / "restore-settings.json"
    given.write_text(json.dumps({"target": "folder", "path": str(appliance["target"])}))
    env = {**env, "SUVERYN_BACKUP_CONFIG": str(tmp_path / "none.json")}
    r = tool(env, "--settings", given, "find", "--json", "--identity", appliance["key"])
    out = json.loads(r.stdout)
    assert r.returncode == 0 and [b["file"] for b in out["backups"]] == [older.name], r.stdout
    assert [(b["file"], b["appliance"]) for b in out["damaged"]] == [(newest.name, "test-appliance")], r.stdout


@needs
def test_a_full_disk_clears_what_is_past_the_retention_first_and_then_says_it_is_full(appliance):
    """Review of the backup strategy: backups past the retention period went only after a success, so a full
    disk failed every night for good. Now they go first; if it still doesn't fit, the step is "space"."""
    env, folder = appliance["env"], appliance["target"] / "suveryn-backups" / "test-appliance"
    assert tool(env, "run").returncode == 0
    newest = next(folder.glob("*.age")).name
    old = folder / "suveryn-backup_test-appliance_20200101T000000Z.tar.zst.age"
    old.write_bytes(b"an old backup")
    (folder / f"{old.name}.sha256").write_text("0  x\n")
    # the newest stays the newest: the old one is past the 30 days
    r = tool({**env, "SUVERYN_BACKUP_TEST_FREE": "1000"}, "run")
    assert r.returncode == 1 and "backup failed (backup.disk_full): the backup disk is full" in r.stdout, r.stdout
    assert not old.exists() and not (folder / f"{old.name}.sha256").exists()  # cleared before the check
    assert sorted(p.name for p in folder.iterdir()) == [newest, f"{newest}.sha256"]  # the newest always stays
    status = json.loads((appliance["var"] / "backup" / "status.json").read_text())
    assert status["last_error"]["failure"]["code"] == "backup.disk_full"


@needs
def test_each_backup_is_read_back_from_the_disk_and_its_checksum_kept_and_compared(appliance):
    """Review of the backup strategy: a backup was checked only by its size. Now it is read back from the
    disk and compared, its checksum stays beside it, and check and restore compare it first."""
    env, folder = appliance["env"], appliance["target"] / "suveryn-backups" / "test-appliance"
    r = tool({**env, "SUVERYN_BACKUP_TEST_CORRUPT": "1"}, "run")
    assert r.returncode == 1 and "backup failed (backup.verification_failed): the backup disk didn't give back what was written" in r.stdout, r.stdout
    assert not list(folder.iterdir())  # nothing half-written left
    assert tool(env, "run").returncode == 0
    [backup] = folder.glob("*.age")
    import hashlib
    sidecar = (folder / f"{backup.name}.sha256").read_text().split()
    assert sidecar == [hashlib.sha256(backup.read_bytes()).hexdigest(), backup.name]
    status = json.loads((appliance["var"] / "backup" / "status.json").read_text())
    assert status["last_success"]["sha256"] == sidecar[0]
    with open(backup, "r+b") as f:  # the disk changes a byte later on
        f.seek(200)
        b = f.read(1)
        f.seek(200)
        f.write(bytes([b[0] ^ 1]))
    r = tool(env, "check", backup, "--identity", appliance["key"])
    assert r.returncode == 1 and "its checksum doesn't match; the disk may be failing" in r.stdout, r.stdout
    # the same damage without the checksum beside it (an older backup, a copied one): still damaged, with the right
    # key. It was once answered "the key doesn't open it", which hides a broken backup (suveryn-tracker#162).
    (folder / f"{backup.name}.sha256").unlink()
    r = tool(env, "check", backup, "--json", "--identity", appliance["key"])
    assert r.returncode == 1 and json.loads(r.stdout.strip().splitlines()[-1])["failure"]["code"] == "backup.damaged", r.stdout
    # and a key that isn't this backup's is still the key
    other = appliance["tmp"] / "other.key"
    subprocess.run(["age-keygen", "-o", str(other)], capture_output=True, check=True)
    r = tool(env, "check", backup, "--json", "--identity", other)
    assert json.loads(r.stdout.strip().splitlines()[-1])["failure"]["code"] == "backup.key_mismatch", r.stdout
    # and a file that holds no key at all says so, not that the backup is damaged
    not_a_key = appliance["tmp"] / "not-a-key.txt"
    not_a_key.write_text("a shopping list\n")
    r = tool(env, "check", backup, "--json", "--identity", not_a_key)
    assert json.loads(r.stdout.strip().splitlines()[-1])["failure"]["code"] == "backup.not_a_key", r.stdout


def test_a_second_usb_disk_for_rotation_is_recognised_and_another_offices_never(tmp_path):
    """Review of the backup strategy: only the one disk chosen in the setup was accepted, so two disks swapped
    weekly (one kept elsewhere) weren't possible. A disk with a suveryn-backups folder is this office's,
    unless the folder is marked with another office's key."""
    m = load()
    listing = {"blockdevices": [
        {"name": "sda", "path": "/dev/sda", "tran": "sata", "type": "disk", "fstype": None, "children": [
            {"name": "sda1", "path": "/dev/sda1", "type": "part", "fstype": "ext4"}]},                      # the appliance's own
        {"name": "sdb", "path": "/dev/sdb", "tran": "usb", "type": "disk", "model": "Extreme  SSD", "serial": "4C53", "children": [
            {"name": "sdb1", "path": "/dev/sdb1", "type": "part", "fstype": "exfat"},
            {"name": "sdb2", "path": "/dev/sdb2", "type": "part", "fstype": "swap"}]},
        {"name": "sdc", "path": "/dev/sdc", "tran": "usb", "type": "disk", "model": "Elements", "serial": None, "fstype": "ntfs"}]}
    assert m.usb_candidates(listing) == [(Path("/dev/sdb1"), "usb-Extreme_SSD_4C53"), (Path("/dev/sdc"), "usb-Elements_sdc")]
    ours, theirs = "age1" + "q" * 58, "age1" + "p" * 58
    top = tmp_path / "suveryn-backups"
    assert not m.office_disk(top, ours)            # no folder: someone's own disk, never written to
    top.mkdir()
    assert m.office_disk(top, ours)                # the office made the folder on its second disk
    (top / m.OFFICE_MARK).write_text(ours + "\n")
    assert m.office_disk(top, ours)
    (top / m.OFFICE_MARK).write_text(theirs + "\n")
    assert not m.office_disk(top, ours)            # another office's (or another appliance's) disk


@needs
def test_the_administrators_key_test_opens_the_newest_backup_and_deletes_the_key(appliance, tmp_path):
    """Review of the backup strategy: the appliance can't read its own backups, so a lost key or a damaged
    backup showed only on the day of a restore. The administrator's test checks the newest with the key,
    restores nothing, and deletes the key whatever happens."""
    drop = tmp_path / "key-test"
    drop.mkdir()
    env = {**appliance["env"], "SUVERYN_BACKUP_KEY_TEST": str(drop)}
    result = appliance["var"] / "backup" / "key-test.json"

    def test_with(key_text):
        (drop / "key").write_text(key_text)
        (drop / "request").write_text("asked\n")
        r = tool(env, "key-test")
        assert not (drop / "key").exists() and not (drop / "request").exists()  # gone, whatever happened
        return r, json.loads(result.read_text())

    r, out = test_with(appliance["key"].read_text())
    assert r.returncode == 1 and out["ok"] is False and out["failure"]["code"] == "backup.not_found"  # nothing backed up yet
    assert tool(env, "run").returncode == 0
    r, out = test_with(appliance["key"].read_text())
    assert r.returncode == 0 and out["ok"] is True and out["file"].startswith("suveryn-backup_test-appliance_"), out
    assert oct(result.stat().st_mode & 0o777) == "0o644" and "AGE-SECRET-KEY" not in result.read_text()
    other = tmp_path / "other.key"
    subprocess.run(["age-keygen", "-o", str(other)], capture_output=True, check=True)
    r, out = test_with(other.read_text())  # another appliance's key, or an old one
    assert r.returncode == 1 and out["ok"] is False and out["failure"]["code"] == "backup.key_mismatch" and "message" not in out  # a code, never a sentence
    passed = out["last_ok"]  # a wrong file keeps the last test that passed (VM regression 03c8f74, finding 4)
    assert passed["at"] and passed["created"]
    r, out = test_with(other.read_text())
    assert out["last_ok"] == passed  # and keeps it through the next wrong file
    r, out = test_with("this is a note, not a key\n")  # a file that isn't a key at all: said so (#164)
    assert r.returncode == 1 and out["failure"]["code"] == "backup.not_a_key" and out["last_ok"] == passed  # a wrong file too
    assert tool(env, "key-test").returncode == 1 and json.loads(result.read_text())["failure"]["code"] == "request.invalid"  # no key given (#164)


@needs
@pytest.mark.skipif(os.geteuid() != 0 or not shutil.which("runuser"), reason="needs root and runuser, as on the appliance")
def test_check_and_the_key_test_read_the_dumps_as_postgresql_without_opening_them_to_everyone(appliance, tmp_path):
    """Pod check of 27 October 2026, finding 1: pg_restore runs as PostgreSQL's superuser, which couldn't open
    root's 0700 work folder, so ``check`` and the key test called every good backup damaged. Run as on the
    appliance: root, with pg_restore through runuser. The work folder sits where postgres may pass (the
    appliance's /var/lib/suveryn/backup is 0755; pytest's own folders are root's 0700)."""
    import pwd
    try:
        pwd.getpwnam("postgres")
    except KeyError:
        pytest.skip("no postgres user")
    state = Path(tempfile.mkdtemp(prefix="suveryn-backup-state-", dir="/var/tmp"))
    try:
        os.chmod(state, 0o755)
        env = {**appliance["env"], "SUVERYN_BACKUP_STATE": str(state)}
        assert tool(env, "run").returncode == 0
        [backup] = (appliance["target"] / "suveryn-backups" / "test-appliance").glob("*.age")
        as_appliance = {**env, "SUVERYN_BACKUP_PG_USER": "postgres"}
        r = tool(as_appliance, "check", backup, "--identity", appliance["key"])
        assert r.returncode == 0 and r.stdout.startswith("usable:"), r.stdout + r.stderr
        drop = tmp_path / "key-test"
        drop.mkdir()
        (drop / "key").write_text(appliance["key"].read_text())
        r = tool({**as_appliance, "SUVERYN_BACKUP_KEY_TEST": str(drop)}, "key-test")
        assert r.returncode == 0, r.stdout + r.stderr
        assert json.loads((state / "key-test.json").read_text())["ok"] is True
        r = tool(as_appliance, "restore", backup, "--identity", appliance["key"], "--yes")  # pg_restore into the databases too
        assert r.returncode == 0, r.stdout + r.stderr
        assert not [p for p in state.iterdir() if p.name.startswith("check-")]  # nothing left behind
    finally:
        shutil.rmtree(state, ignore_errors=True)


def test_the_unpacked_dumps_are_postgresqls_alone(tmp_path, monkeypatch):
    """The work folder: root:postgres 0710; the dumps postgres's own, 0600 in a 0700 folder. Never 0711 with
    readable files, which anyone who lists the backup's state folder could read."""
    if os.geteuid() != 0:
        pytest.skip("needs root")
    import pwd
    try:
        pg = pwd.getpwnam("postgres")
    except KeyError:
        pytest.skip("no postgres user")
    b = load()
    monkeypatch.setattr(b, "PG_USER", "postgres")
    (tmp_path / "work" / "db").mkdir(parents=True)
    (tmp_path / "work" / "db" / "suveryn.dump").write_text("fictional")
    os.chmod(tmp_path / "work" / "db" / "suveryn.dump", 0o644)
    b.hand_dumps_to_postgres(tmp_path / "work")
    work, db, dump = tmp_path / "work", tmp_path / "work" / "db", tmp_path / "work" / "db" / "suveryn.dump"
    assert (work.stat().st_uid, work.stat().st_gid, work.stat().st_mode & 0o777) == (0, pg.pw_gid, 0o710)
    assert (db.stat().st_uid, db.stat().st_mode & 0o777) == (pg.pw_uid, 0o700)
    assert (dump.stat().st_uid, dump.stat().st_mode & 0o777) == (pg.pw_uid, 0o600)


# ---------------------------------------------------------------------------- Administration › Backups
def a_recipient(tmp_path) -> str:
    key = tmp_path / "admin.key"
    subprocess.run(["age-keygen", "-o", str(key)], capture_output=True, check=True)
    return next(line.split(": ")[1] for line in key.read_text().splitlines() if line.startswith("# public key"))


def test_the_hourly_timer_backs_up_once_at_the_offices_hour_or_when_asked(tmp_path, monkeypatch):
    b = load()
    monkeypatch.setattr(b, "STATE", tmp_path)
    tz = dt.timezone(dt.timedelta(hours=1))
    at = lambda h, m=0, day=29: dt.datetime(2026, 10, day, h, m, tzinfo=tz)  # noqa: E731
    utc = lambda d: d.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    s = {"hour": 2}
    assert b.due(s, {"last_attempt": utc(at(2, 0, day=28))}, at(2, 0)) is True  # last night's, so tonight's is due
    assert b.due(s, {"last_attempt": utc(at(2, 0))}, at(3, 0)) is False  # done tonight
    assert b.due(s, {"last_attempt": utc(at(2, 0, day=28))}, at(9, 0)) is True  # off at 02:00: on start, once
    assert b.due(s, {"last_attempt": utc(at(9, 0))}, at(10, 0)) is False
    assert b.due({"hour": 22}, {"last_attempt": utc(at(2, 0))}, at(21, 0)) is False  # not yet
    assert b.due({}, {}, at(2, 0)) is True and b.due({}, {}, at(11, 0)) is False  # never tried: at the hour, 02:00
    (tmp_path / b.RUN_NOW).write_text("asked\n")
    assert b.due(s, {"last_attempt": utc(at(2, 0))}, at(11, 0)) is True  # Back up now


def request(b, tmp_path, body: dict) -> dict:
    (tmp_path / "requests").mkdir(exist_ok=True)
    (tmp_path / "requests" / "request.json").write_text(json.dumps({"id": "0123abcd", **body}))
    b.cmd_request(None)
    assert not (tmp_path / "requests" / "request.json").exists()  # deleted at once: a password may be in it
    return json.loads((tmp_path / "state" / "request-result.json").read_text())


@pytest.fixture
def admin(tmp_path, monkeypatch):
    if not shutil.which("age"):
        pytest.skip("needs age")
    b = load()
    for name, value in (("STATE", tmp_path / "state"), ("REQUESTS", tmp_path / "requests"), ("CONFIG", tmp_path / "backups.json"),
                        ("SHARE_SECRET", tmp_path / "share.secret")):
        monkeypatch.setattr(b, name, value)
    monkeypatch.setattr(b, "usb_disks", lambda: [{"id": "usb-Extreme_SER1", "name": "Extreme", "size_bytes": 10**12}])
    recipient = a_recipient(tmp_path)
    (tmp_path / "backups.json").write_text(json.dumps({"target": "usb", "disk": "usb-Old_SER0", "retention_days": 30,
                                                       "recipient": recipient}))
    return b, recipient


def test_the_administrator_changes_where_when_and_how_long_and_the_key_stays(admin, tmp_path):
    b, recipient = admin
    out = request(b, tmp_path, {"kind": "settings", "target": "usb", "disk": "usb-Extreme_SER1", "retention_days": 90, "hour": 23})
    assert out["ok"] is True and out["key_changed"] is False
    saved = json.loads((tmp_path / "backups.json").read_text())
    assert saved == {"target": "usb", "retention_days": 90, "hour": 23, "recipient": recipient, "disk": "usb-Extreme_SER1"}
    assert oct((tmp_path / "backups.json").stat().st_mode & 0o777) == "0o644"
    out = request(b, tmp_path, {"kind": "settings", "target": "usb", "disk": "usb-Gone_SER9", "retention_days": 7, "hour": 24,
                                "recipient": "age1notakey"})
    assert out["ok"] is False and {f: m["code"] for f, m in out["fields"].items()} == {
        "disk": "backup.disk_gone", "retention_days": "request.invalid", "hour": "request.invalid", "recipient": "request.invalid"}
    assert json.loads((tmp_path / "backups.json").read_text()) == saved  # nothing changed


def test_a_share_keeps_its_password_apart_and_never_in_the_result(admin, tmp_path):
    b, recipient = admin
    share = {"kind": "settings", "target": "share", "protocol": "smb", "address": "\\\\nas.office.lan\\backups", "user": "backup",
             "retention_days": 30, "hour": 2}
    out = request(b, tmp_path, {**share, "password": "not-a-real-password"})
    assert out["ok"] is True and "not-a-real-password" not in json.dumps(out)
    assert (tmp_path / "share.secret").read_text() == "not-a-real-password"
    assert oct((tmp_path / "share.secret").stat().st_mode & 0o777) == "0o600"
    assert "password" not in json.loads((tmp_path / "backups.json").read_text())
    assert request(b, tmp_path, {**share, "keep_password": True})["ok"] is True  # the same share and user: kept
    assert (tmp_path / "share.secret").read_text() == "not-a-real-password"
    assert request(b, tmp_path, {**share, "user": "other", "keep_password": True})["ok"] is True  # another user: not
    assert not (tmp_path / "share.secret").exists()
    nfs = request(b, tmp_path, {**share, "protocol": "nfs", "address": "10.0.0.5:/srv/backups", "password": "ignored"})
    assert nfs["ok"] is True and not (tmp_path / "share.secret").exists()  # NFS: no password kept
    assert request(b, tmp_path, {**share, "address": "nas"})["fields"]["address"]["code"] == "backup.share_address_invalid"


def broken(*_a, **_k):
    raise OSError("/srv/notary-ghent/deed.pdf: an error nobody planned for")


def unplanned_said(failure: dict, journal: str) -> str:
    """A failure nobody planned for: ``system.internal`` with a reference the journal's line has, with where it
    was raised, and never the exception's message."""
    assert failure["code"] == "system.internal"
    ref = failure["params"]["ref"]
    line = next(ln for ln in journal.splitlines() if ref in ln)
    assert "unexpected OSError at " in line and "notary-ghent" not in journal
    assert "broken" in line or line.endswith(" at ?")  # where, as core places it; "?" where core can't be read
    return ref


def test_a_backup_that_fails_in_a_way_nobody_planned_for_is_recorded_with_a_reference(admin, tmp_path, monkeypatch, capsys):
    """Administration and Status show the failure the night it happens, not two days later as a stale backup."""
    b, _ = admin
    monkeypatch.setattr(b, "make", broken)
    assert b.make_and_record() == 1
    status = json.loads((tmp_path / "state" / "status.json").read_text())
    unplanned_said(status["last_error"]["failure"], capsys.readouterr().out)
    monkeypatch.setattr(b, "settings", broken)  # before a backup is even tried
    assert b.make_and_record() == 1
    status = json.loads((tmp_path / "state" / "status.json").read_text())
    unplanned_said(status["last_error"]["failure"], capsys.readouterr().out)


def test_every_reference_a_backup_or_restore_gives_is_handed_over_for_status_once(tmp_path, monkeypatch):
    """suveryn-tracker#295: a failure nobody planned for, and a ``system.internal`` the tool raises on purpose, are
    handed over for Status with their part and log line, once each; never the exception's message."""
    if not os.environ.get("SUVERYN_CORE"):
        pytest.skip("needs a suveryn-core checkout (SUVERYN_CORE), as CI has: the reference is core's")
    refs = tmp_path / "references"
    monkeypatch.setenv("SUVERYN_REFERENCES_DIR", str(refs))
    b = load()

    def handed() -> dict:
        return {p.stem: json.loads(p.read_text()) for p in refs.glob("*.json")}

    try:
        broken()
    except OSError as e:
        unplanned = b.failed(e)
    entry = handed()[unplanned.ref]
    assert (entry["part"], entry["error"]) == ("backup", "OSError") and "broken" in entry["where"]
    try:
        try:
            broken()
        except OSError as e:
            raise b.Failed("system.internal", "copying the files folder failed") from e
    except b.Failed as e:
        on_purpose = e
    assert b.failed(on_purpose) is on_purpose and b.failed(on_purpose) is on_purpose  # twice: handed over once
    entry = handed()[on_purpose.ref]
    assert (entry["part"], entry["error"]) == ("backup", "OSError") and "test_backup.py" in entry["where"]
    assert b.failed(b.Failed("backup.disk_full", "full")).ref is None and len(handed()) == 2  # a code: no reference
    monkeypatch.setattr(b, "PART", "restore")  # as main sets it for a restore
    restoring = b.failed(KeyError("Peeters"))
    assert handed()[restoring.ref]["part"] == "restore"
    assert not any("notary-ghent" in p.read_text() or "Peeters" in p.read_text() for p in refs.glob("*.json"))


def test_a_restore_checks_references_are_handed_over_as_the_restores(tmp_path, monkeypatch, capsys):
    """The review of #295: finding and checking the backups a replacement may restore (the web setup's restore check,
    with --json) printed a reference that was handed over nowhere. Through main, as the web setup runs it: handed
    over, as ``restore``."""
    if not os.environ.get("SUVERYN_CORE"):
        pytest.skip("needs a suveryn-core checkout (SUVERYN_CORE), as CI has: the reference is core's")
    refs = tmp_path / "references"
    monkeypatch.setenv("SUVERYN_REFERENCES_DIR", str(refs))
    b = load()
    assert [b.part_of(c) for c in ("restore", "find", "check", "run", "key-test", "request")] == \
        ["restore", "restore", "restore", "backup", "backup", "backup"]

    class Nowhere:
        def __init__(self, s):
            pass

        def __enter__(self):
            return tmp_path

        def __exit__(self, *exc):
            return False

    def search(folder, identity):
        try:
            raise OSError("/media/usb/notary-ghent: an error nobody planned for")
        except OSError as e:
            raise b.Failed("system.internal", "listing the target failed") from e
    monkeypatch.setattr(b, "settings", lambda for_writing=True: {"target": "usb"})
    monkeypatch.setattr(b, "Target", Nowhere)
    monkeypatch.setattr(b, "search", search)
    monkeypatch.setattr(sys, "argv", ["suveryn-backup", "find", "--json", "--identity", str(tmp_path / "key")])
    assert b.main() == 1
    out = json.loads(capsys.readouterr().out)
    ref = out["failure"]["params"]["ref"]
    entry = json.loads((refs / f"{ref}.json").read_text())
    assert (entry["part"], entry["error"]) == ("restore", "OSError") and "notary-ghent" not in json.dumps(entry)


def test_a_request_or_key_test_that_fails_in_a_way_nobody_planned_for_is_still_answered(admin, tmp_path, monkeypatch, capsys):
    """The page waits for an answer: it gets one with a reference, never a wait that ends in 'unavailable'."""
    b, _ = admin
    monkeypatch.setattr(b, "usb_disks", broken)
    out = request(b, tmp_path, {"kind": "disks"})
    assert out["ok"] is False
    unplanned_said(out["failure"], capsys.readouterr().out)
    monkeypatch.setattr(b, "KEY_TEST", tmp_path / "key-test")
    (tmp_path / "key-test").mkdir()
    (tmp_path / "key-test" / "key").write_text("AGE-SECRET-KEY-1NOTAREALKEY\n")
    monkeypatch.setattr(b, "settings", broken)
    assert b.cmd_key_test(None) == 1
    result = json.loads((tmp_path / "state" / "key-test.json").read_text())
    assert result["ok"] is False and not (tmp_path / "key-test" / "key").exists()
    unplanned_said(result["failure"], capsys.readouterr().out)


def test_a_new_recovery_key_is_said_and_a_bad_request_is_ignored(admin, tmp_path):
    b, recipient = admin
    (tmp_path / "x").mkdir()
    new = a_recipient(tmp_path / "x")  # the administrator made a new recovery key
    out = request(b, tmp_path, {"kind": "settings", "target": "usb", "disk": "usb-Extreme_SER1", "retention_days": 30, "hour": 2,
                                "recipient": new})
    assert out["ok"] is True and out["key_changed"] is True
    assert json.loads((tmp_path / "backups.json").read_text())["recipient"] == new
    (tmp_path / "requests" / "request.json").write_text('{"id": "../../etc", "kind": "run"}')
    assert b.cmd_request(None) == 1 and not (tmp_path / "requests" / "request.json").exists()


def test_the_disks_and_back_up_now(admin, tmp_path, monkeypatch):
    b, _ = admin
    assert request(b, tmp_path, {"kind": "disks"})["disks"] == [{"id": "usb-Extreme_SER1", "name": "Extreme", "size_bytes": 10**12}]
    started = []
    monkeypatch.setattr(b.subprocess, "run", lambda cmd, **k: started.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    assert request(b, tmp_path, {"kind": "run"})["ok"] is True
    assert started == [["systemctl", "start", "--no-block", "suveryn-backup.service"]] and (tmp_path / "state" / b.RUN_NOW).exists()


def test_a_share_is_tested_by_signing_in_and_writing(admin, tmp_path, monkeypatch):
    b, _ = admin
    monkeypatch.setattr(b, "reachable", lambda protocol, host: "backup.share_not_local" if host == "files.example.com" else None)
    smb = {"kind": "test-share", "protocol": "smb", "address": "//nas.office.lan/backups", "user": "backup", "password": "x"}
    out = request(b, tmp_path, {**smb, "address": "//files.example.com/b"})
    assert out["ok"] is False and out["failure"]["code"] == "backup.share_not_local" and "error" not in out
    def refused(step, cmd, **k):
        raise b.Failed(step, "mount failed: mount error(13): Permission denied")
    monkeypatch.setattr(b, "run", refused)
    monkeypatch.setattr(b, "TEST_MOUNT", tmp_path / "mnt")
    monkeypatch.setattr(b, "CREDENTIALS", tmp_path)  # /run is root's: the test runs as anyone (VM check, finding 7)
    assert request(b, tmp_path, smb)["failure"]["code"] == "backup.share_login_refused"
    # and at the nightly backup, with the saved password: the same code, not "can't be reached" (#164)
    monkeypatch.setattr(b, "MOUNT", tmp_path / "nightly")
    monkeypatch.setattr(b, "SHARE_SECRET", tmp_path / "no-secret")
    with pytest.raises(b.Failed) as e:
        with b.Target({"target": "share", "protocol": "smb", "address": "//nas.office.lan/backups", "user": "backup"}):
            pass
    assert e.value.code == "backup.share_login_refused"
    def unreachable(step, cmd, **k):
        raise b.Failed(step, "mount failed: mount error(112): Host is down")
    monkeypatch.setattr(b, "run", unreachable)
    with pytest.raises(b.Failed) as e:
        with b.Target({"target": "share", "protocol": "smb", "address": "//nas.office.lan/backups", "user": "backup"}):
            pass
    assert e.value.code == "backup.target_unreachable"
    monkeypatch.setattr(b, "run", refused)

    # signed in, and may not write: that is the share's permissions, not the user name or the password (#162)
    def read_only(step, cmd, **k):
        raise b.Failed("backup.target_unreachable", "can't write to the backup target: Permission denied")
    monkeypatch.setattr(b, "run", read_only)
    assert request(b, tmp_path, smb)["failure"]["code"] == "backup.share_not_writable"


def test_the_web_setups_disk_id_finds_the_disk_whatever_udev_calls_it(monkeypatch):
    b = load()
    listing = {"blockdevices": [{"name": "sdb", "path": "/dev/sdb", "tran": "usb", "type": "disk", "vendor": "SanDisk ",
                                 "model": "Extreme  55AE", "serial": "3233", "children": [
                                     {"name": "sdb1", "path": "/dev/sdb1", "type": "part", "fstype": "exfat"}]}]}
    monkeypatch.setattr(b, "lsblk_usb", lambda: listing)
    assert b.disk_id(listing["blockdevices"][0]) == "usb-Extreme_55AE_3233"
    assert b.usb_partition("usb-Extreme_55AE_3233") == Path("/dev/sdb1")
    with pytest.raises(b.Failed) as e:
        b.usb_partition("usb-Other_1")
    assert e.value.code == "backup.target_unreachable"
    listing["blockdevices"][0]["children"][0]["fstype"] = "btrfs"  # formatted again since the setup (#164)
    with pytest.raises(b.Failed) as e:
        b.usb_partition("usb-Extreme_55AE_3233")
    assert e.value.code == "backup.file_system_unsupported"


def test_a_chosen_disk_that_cant_be_used_is_said_so_when_no_other_disk_of_the_office_is_there(monkeypatch, tmp_path):
    """Rotation: another of the office's disks would be used instead; with none, the chosen disk's own reason (#164)."""
    b = load()
    listing = {"blockdevices": [{"name": "sdb", "path": "/dev/sdb", "tran": "usb", "type": "disk", "model": "Extreme",
                                 "serial": "1", "children": [{"name": "sdb1", "path": "/dev/sdb1", "type": "part", "fstype": "btrfs"}]}]}
    monkeypatch.setattr(b, "lsblk_usb", lambda: listing)
    target = b.Target({"target": "usb", "disk": "usb-Extreme_1", "recipient": "age1" + "q" * 58}, mount=tmp_path / "mnt")
    with pytest.raises(b.Failed) as e:
        target._usb("nosuid")
    assert e.value.code == "backup.file_system_unsupported"


def test_what_blkid_says_of_the_chosen_disk_decides_between_unusable_and_unreachable(monkeypatch, tmp_path):
    """lsblk lists the disk with a file system the appliance uses; blkid, asked just after, says another one (formatted
    again in between) or none (pulled out, or failing): only the first is "can't be used" (#164)."""
    b = load()
    listing = {"blockdevices": [{"name": "sdb", "path": "/dev/sdb", "tran": "usb", "type": "disk", "model": "Extreme",
                                 "serial": "1", "children": [{"name": "sdb1", "path": "/dev/sdb1", "type": "part", "fstype": "exfat"}]}]}
    monkeypatch.setattr(b, "lsblk_usb", lambda: listing)
    target = b.Target({"target": "usb", "disk": "usb-Extreme_1", "recipient": "age1" + "q" * 58}, mount=tmp_path / "mnt")
    real = subprocess.run
    for says, code in (("btrfs\n", "backup.file_system_unsupported"), ("", "backup.target_unreachable")):
        monkeypatch.setattr(b.subprocess, "run", lambda cmd, *a, said=says, **k: subprocess.CompletedProcess(cmd, 0, said, "")
                            if cmd[0] == "blkid" else real(cmd, *a, **k))
        with pytest.raises(b.Failed) as e:
            target._usb("nosuid")
        assert e.value.code == code, says


@needs
def test_the_time_zone_travels_by_its_name(appliance):
    """The read-only system keeps its time zone as host/localtime, a link to /usr/share/zoneinfo/<zone>: an absolute
    link, which a restore refuses. The backup holds the zone's IANA name in its manifest instead, never the link,
    and the restore makes the link again from the name: any zone, not one in particular."""
    env, var = appliance["env"], appliance["var"]
    (var / "host" / "localtime").symlink_to("/usr/share/zoneinfo/America/New_York")
    r = tool(env, "run")
    assert r.returncode == 0, r.stdout + r.stderr
    [backup] = (appliance["target"] / "suveryn-backups" / "test-appliance").glob("*.age")
    assert tool(env, "check", backup, "--identity", appliance["key"]).returncode == 0
    (var / "host" / "localtime").unlink()
    (var / "host" / "localtime").symlink_to("/usr/share/zoneinfo/Etc/UTC")
    r = tool(env, "restore", backup, "--identity", appliance["key"], "--yes")
    assert r.returncode == 0, r.stdout + r.stderr
    assert os.readlink(var / "host" / "localtime") == "/usr/share/zoneinfo/America/New_York"


def test_a_time_zone_this_appliance_doesnt_know_keeps_its_own(tmp_path, monkeypatch):
    """The name is checked before a link is made from it: an IANA name this appliance has, or nothing changes."""
    b = load()
    monkeypatch.setattr(b, "VAR", tmp_path)
    (tmp_path / "host").mkdir()
    b.set_time_zone("Europe/Brussels")
    assert b.time_zone() == "Europe/Brussels"
    for bad in ("Mars/Olympus_Mons", "../../etc/passwd", "/etc/passwd", "", None):
        b.set_time_zone(bad)
        assert b.time_zone() == "Europe/Brussels"
    with pytest.raises(b.Failed, match="time zone"):
        b.checked_manifest({"format": b.FORMAT, "databases": dict(b.DATABASES), "files": [], "appliance": "a",
                            "created": "2026-10-30T00:00:00Z", "time_zone": "../x"})


def test_a_backup_in_a_newer_format_says_so_and_another_format_is_damaged():
    """A backup made by a newer sūveryn is not damaged: this appliance is too old for it (#164)."""
    b = load()
    for fmt, code in ((b.FORMAT + 1, "backup.version_too_new"), (b.FORMAT - 1, "backup.damaged"), ("2", "backup.damaged"),
                      (None, "backup.damaged")):
        with pytest.raises(b.Failed) as e:
            b.checked_manifest({"format": fmt, "databases": dict(b.DATABASES), "files": [], "appliance": "a",
                                "created": "2026-10-30T00:00:00Z"})
        assert e.value.code == code, fmt


@needs
def test_a_link_a_restore_would_refuse_stops_the_backup_before_it_is_written(appliance):
    """VM regression of 29 October, finding 12: with an absolute link in a folder, every backup was written
    without complaint and then couldn't be read. It is refused at the backup now, and nothing is written."""
    env, var = appliance["env"], appliance["var"]
    (var / "etc" / "etc").symlink_to("/var/lib/suveryn/etc")
    r = tool(env, "run")
    assert r.returncode != 0 and "a link a restore would refuse (etc)" in (r.stdout + r.stderr)
    assert not list((appliance["target"]).rglob("*.age"))
    # its own step, which the page words (VM regression e0f2e26, finding 5)
    assert json.loads((var / "backup" / "status.json").read_text())["last_error"]["failure"]["code"] == "backup.link_unsafe"


def test_a_restore_stops_and_starts_only_the_units_systemd_has(monkeypatch):
    """VM regression of 29 October, finding 2: on a machine that had only run image, stopping keycloak failed
    the restore ("Unit keycloak.service not found")."""
    b = load()
    have = {"keycloak", "nginx"}
    monkeypatch.setattr(b.subprocess, "run", lambda argv, **k: subprocess.CompletedProcess(argv, 0 if argv[-1] in have else 1))
    assert b.existing(["suveryn-gateway", "keycloak", "suveryn-llm", "nginx"]) == ["keycloak", "nginx"]


def test_after_the_swap_a_service_that_doesnt_start_isnt_a_failed_restore():
    """VM regression of 29 October, finding 3: the final restart sat inside the restore's try, so nginx failing
    to start read as "restore failed" after the data was already in place. It comes after, and is said apart."""
    src = TOOL.read_text()
    body = src[src.index("def restore_file("):src.index("def folder_beside(")]
    assert body.index('say(f"restored the backup made') < body.index('"restart", *units')
    assert "restored; these services didn't start again yet" in body


def test_a_folders_mode_is_kept_less_group_and_other_write_and_the_data_filter_still_refuses(tmp_path):
    """suveryn-tracker#341: the unpack's filter keeps a folder's mode as backed up, less group and other write and with
    the owner's own rwx; everything else is tar's "data" filter (a link out of the folder is still refused)."""
    import tarfile
    b = load()

    def entry(name, kind, mode, link=""):
        m = tarfile.TarInfo(name)
        m.type, m.mode, m.linkname = kind, mode, link
        return m
    assert b.restored(entry("files/etc", tarfile.DIRTYPE, 0o755), str(tmp_path)).mode == 0o755
    assert b.restored(entry("files/etc/tls", tarfile.DIRTYPE, 0o750), str(tmp_path)).mode == 0o750
    assert b.restored(entry("files/host", tarfile.DIRTYPE, 0o4777), str(tmp_path)).mode == 0o755
    assert b.restored(entry("files/nginx", tarfile.DIRTYPE, 0o055), str(tmp_path)).mode == 0o755
    assert b.restored(entry("files/etc/x.env", tarfile.REGTYPE, 0o666), str(tmp_path)).mode == 0o644  # the filter's own
    with pytest.raises(tarfile.FilterError):
        b.restored(entry("files/etc/out", tarfile.SYMTYPE, 0o777, "/etc/shadow"), str(tmp_path))
