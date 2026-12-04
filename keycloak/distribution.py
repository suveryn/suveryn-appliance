"""The Keycloak the appliance pins, for what runs one outside an appliance: the live test and the screenshots.

    from distribution import unpacked
    home = unpacked(folder)          # folder/keycloak-<version>, from the checked archive

The version, the address and the SHA-256 are provision/versions.json's, the same entry suveryn-provision
installs from: nothing here names a version (suveryn-tracker#223). The archive is kept in
~/.cache/suveryn/keycloak (SUVERYN_KEYCLOAK_CACHE names another folder) and checked against the SHA-256
every time it is unpacked, kept or new; a download that fails or doesn't match is tried once more. A folder
already unpacked is used as it is.
Python 3.11+, stdlib only.
"""

import hashlib
import json
import os
import sys
import tarfile
import urllib.request
from pathlib import Path

VERSIONS = Path(__file__).resolve().parents[1] / "provision" / "versions.json"


def pin() -> dict:
    """{"version", "url", "sha256"}: the Keycloak suveryn-provision installs."""
    return json.loads(VERSIONS.read_text())["keycloak"]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def archive(download=None) -> Path:
    """The pinned archive, checked. Raises SystemExit when two downloads in a row fail or don't match.
    ``download(url, path)`` stands in for the real download in the tests."""
    download = download or urllib.request.urlretrieve
    wanted = pin()
    cache = Path(os.environ.get("SUVERYN_KEYCLOAK_CACHE") or Path.home() / ".cache" / "suveryn" / "keycloak")
    path = cache / Path(wanted["url"]).name
    if path.exists() and sha256(path) == wanted["sha256"]:
        return path
    cache.mkdir(parents=True, exist_ok=True)
    problem = ""
    for _ in range(2):  # once more after a failure: a download hiccup is not ours (suveryn-tracker#223)
        part = path.with_name(path.name + ".part")
        try:
            print(f"downloading {wanted['url']}", file=sys.stderr)
            download(wanted["url"], part)
            if sha256(part) == wanted["sha256"]:
                part.replace(path)
                return path
            problem = f"its SHA-256 isn't {wanted['sha256']}"
        except OSError as e:
            problem = str(e)
        finally:
            part.unlink(missing_ok=True)
    raise SystemExit(f"Keycloak {wanted['version']} couldn't be fetched from {wanted['url']}: {problem}")


def unpacked(into: Path) -> Path:
    """Unpack the pinned Keycloak under ``into`` (unless it is there) and return its home folder."""
    home = into / f"keycloak-{pin()['version']}"
    if not (home / "bin" / "kc.sh").exists():
        into.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive()) as t:
            t.extractall(into, filter="data")
    return home
