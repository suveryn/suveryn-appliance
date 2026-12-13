#!/usr/bin/env python3
"""A stand-in for the restore's two tools, for the browser check's restore (browser_check.py --restore) on a machine
without PostgreSQL, Keycloak or a share: `suveryn-backup find` and `check` answer one fictional backup, and
`suveryn-provision restore` prints the same "== step" lines at a readable pace and does to the web what the real
restore does. At the restore step the backup's settings and site take the place of the setup's: the old appliance's
certificate and real nginx site (provision's own tls() and reverse_proxy()), its setup-complete, no setup locations,
nginx restarted on them, as suveryn-backup's restore does (VM regression of 13 December 2026, suveryn-tracker#366).
Never on an appliance.

    SUVERYN_BACKUP_TOOL=setup/tests/stand_in_restore.py SUVERYN_PROVISION=setup/tests/stand_in_restore.py
    (STAND_IN_RESTORE_FAIL_AT=Verify to fail there, after the backup's settings came in)
"""

import argparse
import importlib.machinery
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OLD = "notary-brussels-01"  # the appliance the fictional backup comes from
BACKUP = {"file": f"suveryn-backup_{OLD}_20261023T023000Z.tar.zst.age", "at": "2026-10-23T02:30:00Z", "appliance": OLD,
          "size": 1_048_576}

ap = argparse.ArgumentParser()
ap.add_argument("--settings", type=Path, required=True)
ap.add_argument("--share-secret", type=Path)
ap.add_argument("command", choices=["find", "check", "restore"])
ap.add_argument("file", nargs="?")
ap.add_argument("--json", action="store_true")
ap.add_argument("--on-target", action="store_true")
ap.add_argument("--identity", type=Path, required=True)
ap.add_argument("--backup")
a = ap.parse_args()
assert "AGE-SECRET-KEY-1" in a.identity.read_text() and json.loads(a.settings.read_text())["target"] in ("usb", "share")

if a.command == "find":
    print(json.dumps({"found": True, "backups": [BACKUP], "damaged": []}))
    sys.exit(0)
if a.command == "check":
    assert a.file == BACKUP["file"]
    print(json.dumps({"usable": True, "file": BACKUP["file"], "created": BACKUP["at"], "appliance": OLD}))
    sys.exit(0)

loader = importlib.machinery.SourceFileLoader("provision", str(REPO / "provision" / "suveryn-provision"))
p = importlib.util.module_from_spec(importlib.util.spec_from_loader("provision", loader))
loader.exec_module(p)
assert a.backup == BACKUP["file"]
p.step("PostgreSQL 16 + pgvector")
time.sleep(2)
p.step("Restoring the backup")
time.sleep(2)
host = f"{OLD}.local"
p.tls(host, None, None)                      # the backup's certificate
p.reverse_proxy(host, True)                  # the backup's site
(p.ETC / "nginx-setup.conf").unlink(missing_ok=True)  # the backup's settings folder has no setup locations
(p.ETC / "setup-complete").write_text("2026-10-01T09:00:00Z\n")
p.start_nginx()
print(f"restored the backup made {BACKUP['at']} on {OLD}: suveryn, keycloak and etc, host, network, nginx", flush=True)
for title in ("Model files (suveryn-core models/manifest.json)", "Network mode", "The appliance's name",
              "Starting the services", "Verify"):
    p.step(title)
    p.note(f"(stand-in) {title}")
    time.sleep(2)
    if os.environ.get("STAND_IN_RESTORE_FAIL_AT") and title.startswith(os.environ["STAND_IN_RESTORE_FAIL_AT"]):
        p.fail(f"{title}: failed (stand-in failure, after the backup's settings came in)")
print(f"   restored: https://{host} is this appliance now", flush=True)
sys.exit(0)
