"""distribution.py: the pinned Keycloak's archive is checked every time, and a failed download is tried once more.

No network: the download is a stand-in, and the pin is a small archive made here.
"""

import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import distribution  # noqa: E402


@pytest.fixture
def pinned(tmp_path, monkeypatch):
    """A stand-in for versions.json's Keycloak: a tiny archive with bin/kc.sh, and where it would be kept."""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as t:
        script = b"#!/bin/sh\n"
        info = tarfile.TarInfo("keycloak-1.2.3/bin/kc.sh")
        info.size = len(script)
        t.addfile(info, io.BytesIO(script))
    versions = tmp_path / "versions.json"
    versions.write_text(json.dumps({"keycloak": {"version": "1.2.3", "url": "https://downloads.example/keycloak-1.2.3.tar.gz",
                                                 "sha256": hashlib.sha256(data.getvalue()).hexdigest()}}))
    monkeypatch.setattr(distribution, "VERSIONS", versions)
    monkeypatch.setenv("SUVERYN_KEYCLOAK_CACHE", str(tmp_path / "cache"))
    return data.getvalue()


def downloads(*answers):
    """A download that gives each answer in turn (bytes to write, or an error to raise) and counts its calls."""
    calls = []

    def download(url, path):
        calls.append(url)
        answer = answers[len(calls) - 1]
        if isinstance(answer, Exception):
            raise answer
        Path(path).write_bytes(answer)
    download.calls = calls
    return download


def test_the_pin_is_the_one_provisioning_installs():
    pin = distribution.pin()
    assert pin["version"] in pin["url"] and len(pin["sha256"]) == 64
    assert distribution.VERSIONS.name == "versions.json" and distribution.VERSIONS.parent.name == "provision"


def test_a_good_download_is_kept_and_not_fetched_again(pinned, tmp_path):
    first = downloads(pinned)
    path = distribution.archive(first)
    assert path.read_bytes() == pinned and len(first.calls) == 1
    again = downloads()
    assert distribution.archive(again) == path and again.calls == []


def test_a_kept_archive_that_no_longer_matches_is_fetched_again(pinned, tmp_path):
    path = distribution.archive(downloads(pinned))
    path.write_bytes(b"something else")
    again = downloads(pinned)
    assert distribution.archive(again).read_bytes() == pinned and len(again.calls) == 1


@pytest.mark.parametrize("first", [OSError("connection reset"), b"cut off halfway"])
def test_a_failed_download_is_tried_once_more(pinned, first):
    download = downloads(first, pinned)
    assert distribution.archive(download).read_bytes() == pinned and len(download.calls) == 2


def test_two_bad_downloads_stop_with_the_reason_and_keep_nothing(pinned, tmp_path):
    download = downloads(b"not Keycloak", b"not Keycloak")
    with pytest.raises(SystemExit, match="SHA-256"):
        distribution.archive(download)
    assert len(download.calls) == 2 and list((tmp_path / "cache").iterdir()) == []


def test_unpacked_gives_the_home_folder_and_unpacks_once(pinned, tmp_path, monkeypatch):
    monkeypatch.setattr(distribution.urllib.request, "urlretrieve", downloads(pinned))
    home = distribution.unpacked(tmp_path / "into")
    assert home == tmp_path / "into" / "keycloak-1.2.3" and (home / "bin" / "kc.sh").exists()
    monkeypatch.setattr(distribution.urllib.request, "urlretrieve", downloads())  # a second download would fail
    (tmp_path / "cache" / "keycloak-1.2.3.tar.gz").unlink()
    assert distribution.unpacked(tmp_path / "into") == home
