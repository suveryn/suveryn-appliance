# Provisioning

`suveryn-provision` installs and wires up every runtime service [suveryn-core](https://github.com/suveryn/suveryn-core)
needs on a fresh Ubuntu 26.04 or 24.04 machine with an NVIDIA GPU, then checks them end to end. It
runs directly on a test machine, inside the Packer test image's build, and on the appliance at first
boot. The read-only system ([`image/mkosi`](../image/mkosi/README.md)) doesn't run `image`: its build
takes the services `image/mkosi/prebuild-services` built beforehand (`prebuild --read-only-image`) from
`image/mkosi/prebuilt/` and checks them with `check-prebuilt`.

```bash
sudo provision/suveryn-provision install --public-url https://suveryn.office.example \
     --network-mode connected [--outbound approved|all] --site on-premises [--models-from /media/suveryn-models] \
     [--packs-from ../suveryn-packs]
sudo provision/suveryn-provision verify            # again later, any time
sudo provision/suveryn-provision services start    # start | stop | restart | status
```

| Subcommand | What it does |
|---|---|
| `install` | `image` and `first-boot` in one go, without the web setup: a test or staging machine, answered on the command line. No firewall of its own |
| `image` | Everything the same for every office (needs network): users, packages, suveryn-core, llama-server, Keycloak, the reader sandbox, the chat UI, the nginx snippets, the backup units, the services' units (not enabled) and the network-mode tool, so that a machine can be restored before any first boot, and the web setup's units |
| `first-boot` | Everything unique to this machine and office: the GPU licence and memory checks, the network mode and its enforcement, PostgreSQL, Keycloak and the realm, the models' settings, TLS, the site, the services, `verify`. The web setup runs it with `--administrator`; `--config first-boot.env` reads the settings from a file; `--test-machine` (with `--site test`) leaves the firewall out. Runs once (`/var/lib/suveryn/.first-boot-done`) |
| `restore` | A replacement machine becomes the office's appliance again from a backup (the web setup's restore, #56): PostgreSQL, `suveryn-backup restore`, then this machine's models, the network mode, the old name, the trust bundle, the services and `verify` |
| `prebuild` | Builds llama-server, Keycloak and the chat UI as an image needs them (`image/packer/prebuild.sh`); with `--read-only-image` also suveryn-core compiled, its models in `/opt/suveryn/hf` and the CUDA libraries (`image/mkosi/prebuild-services`) |
| `check-prebuilt` | The read-only system's build: the services in `--root` (`image/mkosi/prebuilt`) are the pinned ones, or the build stops |
| `services` | `start`, `stop`, `restart` or `status` of the services: systemd, or the test runner without it (below) |
| `verify` | Checks every service end to end (below) |

Every step is idempotent: running `install` again continues where it stopped or changes nothing.
It ends by restarting the services, so after an update they run the new code (a start alone left a
running gateway on the old one).
Secrets are generated on the machine and never printed.

## What it installs

| Service | How | Where |
|---|---|---|
| PostgreSQL + pgvector | Ubuntu's packages: PostgreSQL 18 on 26.04, 16 on 24.04 (only the legacy Packer test image, [until it is retired](../image/mkosi/README.md), and the RunPod dev pod); databases `suveryn` and `keycloak`, each with its own role and a random password; extension `vector`. The `suveryn` role may checkpoint and switch the WAL file (`pg_checkpoint`, `pg_switch_wal()`) and `wal_recycle` is off: suveryn-core flushes the WAL a few seconds after a deletion, so the deleted text doesn't stay in it for hours (backups keep it until they roll over). suveryn-core creates its own tables when the gateway starts (`CREATE TABLE IF NOT EXISTS`), so there are no migrations | `127.0.0.1:5432` |
| suveryn-core | At the commit in [`versions.json`](versions.json), `uv sync --locked --all-packages --no-dev`, and `.suveryn-built` saying the commit (Status's version and the backups' manifest read it); its embedding and Docling models with `suveryn-fetch-models` | `/opt/suveryn/core`; models in `/var/lib/suveryn/hf`, or in the read-only system's image at `/opt/suveryn/hf` |
| Packs | The certified profession packs ([suveryn-packs](https://github.com/suveryn/suveryn-packs), private; core's `suveryn_playbooks.packs`): `/var/lib/suveryn/packs` holds one entry per pack, a link to the pack's current version among the installed packs bundles (`/var/lib/suveryn/bundles/packs/<name>/<version>`; the installer and `bundle install` make a bundle current, `first-boot` and `restore` give a pack that has none its newest). On a test machine `--packs-from <checkout>` (`PACKS_FROM` in `first-boot.env`) copies a checkout's pack folders in instead, unsigned; the read-only system refuses it. Every playbook in the directory is then loaded with core's loader, so a pack that doesn't load stops provisioning, not the gateway. Empty is fine: core's reference playbook only | `/var/lib/suveryn/packs`; `SUVERYN_PACKS_DIR` in `gateway.env` |
| llama-server | Built from llama.cpp at the pinned commit with CUDA, without llama.cpp's own web page (it would be downloaded during the build, unpinned; sūveryn has its own chat UI); the LLM files from suveryn-core's `models/manifest.json` (a model may be several files; llama-server is given the first and finds the others beside it), each downloaded at the publisher's revision the manifest names and checked against its size and sha256: from an installed signed model bundle when one has them (used where they are), else downloaded or copied from `--models-from`; router presets written from the manifest with suveryn-core's `models/scripts/presets.py`, each model with the options the manifest gives it. The router starts a model when a question needs one; when a model's process crashes, `suveryn-llm-reload.timer` starts loading it again within about 30 s, while no other model runs, and stops trying after three failed loads in a row ([`suveryn-llm-reload`](suveryn-llm-reload), suveryn-tracker#97) | `127.0.0.1:8080`; files in `/var/lib/suveryn/bundles/model/…` (bundles) or `/var/lib/suveryn/models`; `/etc/suveryn/llama-presets.ini` |
| Keycloak 26.8 | The pinned release (sha256 checked), on Java 21 (`JAVA_HOME` in its unit, also where Ubuntu has newer Java); the sūveryn theme ([`keycloak/theme`](../keycloak/theme/README.md)); the production realm ([`keycloak/realm`](../keycloak/realm/README.md): sslRequired all, 180-day events, exact redirect URLs, a new client secret, passwords of 15 characters, and with `first-boot --administrator FILE` the office's administrator from the web setup), imported once and the realm file deleted. Its unit wants PostgreSQL rather than requiring it, so a stopped database doesn't stop Keycloak: sign-ins fail meanwhile and work again within about ten seconds of its return; should Keycloak stop on its own, systemd starts it again (`Restart=always`). Before each start the unit empties Keycloak's gzip copies of the theme (`data/tmp/kc-gzip-cache`), which outlived a new theme | `127.0.0.1:8180/idp`, management `127.0.0.1:9000` |
| The reader sandbox | [`reader-sandbox`](../reader-sandbox/README.md): user `suveryn-reader`, its inbox and work folder, the wrapper, and sudo for the gateway to start it as the reader. The gateway's `SUVERYN_EXTRACT_WRAPPER` points at it; `SUVERYN_EXTRACT_UNSANDBOXED` is never set. The calculator behind an answer's calculations (LibreOffice Calc) runs in it too, as `suveryn-calculator` with a folder of its own (`SUVERYN_CALCULATOR_WRAPPER`) | `/opt/suveryn/bin/suveryn-reader-sandbox`, `/var/lib/suveryn/{inbox,reader,calculator}` |
| suveryn-core's gateway | systemd unit, user `suveryn` | `127.0.0.1:8000` |
| Network mode | [`network-mode`](../network-mode/README.md), from `--network-mode` and `--outbound` (asked on a console when omitted). On the appliance (not on a test machine: `install` or `first-boot --test-machine`) also its enforcement. What comes in: on the read-only system the image's nftables table `suveryn_inbound` (`suveryn-inbound.service`), on an ordinary Ubuntu ufw; 80 and 443 only. What goes out: the `suveryn-egress` rules and the `suveryn-dns` resolver, and `/etc/resolv.conf` pointing at that resolver | `/etc/suveryn/network-mode.env`, `approved-destinations`, `dnsmasq.conf` |
| Cases | `SUVERYN_CASES_DEFAULT_ACCESS` in `gateway.env`, from `--cases-access` (or `CASES_ACCESS` in `first-boot.env`): `members` (the default, fail closed: a new case is its members' only) or `office` (everyone signed in reads a new case; for a notary office, where all staff share the same secrecy). Its manager can restrict a case either way. `SUVERYN_CASES_KEEP`, from `--cases-keep` (or `CASES_KEEP`): how long a closed case is kept before the gateway deletes it with its documents and conversations: `6m`, `1y`, `5y` or `manual` (the default: nothing is chosen for the office; a closed case stays until someone deletes it). `SUVERYN_CONVERSATIONS_KEEP`, from `--conversations-keep` (or `CONVERSATIONS_KEEP`): how long saved conversations are kept, counted from their last change, in cases too: `6m`, `1y`, `5y` or `manual` (the default: until their owner deletes them). See suveryn-core's `docs/design/cases.md` (suveryn-tracker#10) and the [data lifecycle](https://github.com/suveryn/suveryn-docs/blob/main/administration/data-lifecycle.md) (#31). All three are initial values: the web setup asks none of them (it throws as few hurdles as possible, and the defaults fail safe), and an administrator changes them in the dashboard's office settings | `/etc/suveryn/gateway.env` |
| The chat UI | Built from suveryn-core with a pinned Node (`npm ci`, every package by hash) | `/opt/suveryn/ui` |
| The web setup | [`setup`](../setup/README.md) (`image`): the `suveryn-setup` user and units, so that the first start opens `https://<name>.local/` for the office's answers; they run `first-boot` with them | `suveryn-setup.service`, `suveryn-setup-provision.path` |
| Backups | [`backup`](../backup/README.md) (`image`): `suveryn-backup.timer` (hourly; it backs up at the office's hour once a target is set), `suveryn-backup-key-test.path` and `suveryn-backup-request.path` (the administrator's key test and requests), their `.service` units, and the folders in `/run/suveryn` for the gateway's requests (`tmpfiles.d/suveryn-backup.conf`). The read-only system has them built in | `/etc/systemd/system/suveryn-backup*`, `/etc/suveryn/backups.json` |
| The clock | [`clock`](../clock/README.md) (`image`): `suveryn-clock-request.path` and its `.service` (the gateway's requests to nudge the clock when the browsers agree it is off, or an administrator's *Set to this PC's time*), and the folder in `/run/suveryn` for them (`tmpfiles.d/suveryn-clock.conf`). The read-only system has them built in | `/etc/systemd/system/suveryn-clock-request.*` |
| TLS and the reverse proxy | [`reverse-proxy`](../reverse-proxy/README.md): nginx on one https origin for the UI, the gateway and Keycloak, strict security headers; the office's certificate (`--tls-cert`, `--tls-key`) or one from a local CA made on the machine. The machine reaches its own name through a line in `/etc/hosts`; where cloud-init is (a cloud VM, not the stick), it is told to leave `/etc/hosts` alone, or it drops that line at the next boot and sign-in stays down | `:443` (and `:80`, redirecting), `/etc/suveryn/tls` |

Configuration lives in `/etc/suveryn`: `gateway.env`, `keycloak.env` and `gateway-oidc.env` (each
0600, owned by the service that reads it), `llama-presets.ini`, `network-mode.env`,
`approved-destinations` and `dnsmasq.conf`. The systemd units are in [`systemd/`](systemd):
`suveryn-llm`, `keycloak`, `suveryn-gateway`, `suveryn-llm-reload` (its timer, every 30 s), and on the appliance `suveryn-egress` and `suveryn-dns`
(the network mode). On the read-only system they are in the image, in `/usr/lib/systemd/system`.

## The GPU licence check

NVIDIA's GeForce driver licence forbids datacenter deployment. With a GeForce card, `--site` must
say where the machine runs, and the answer is printed at the top of the output:

| `--site` | GeForce card | Datacenter-class card |
|---|---|---|
| `on-premises` | Continues: the office's own premises | Continues |
| `datacenter` | **Stops**: a hosted installation needs a datacenter-class GPU | Continues |
| `test` | Continues, marked `!!` as a test or development machine that must never be delivered from a datacenter | Continues |
| not given | **Stops** and asks | Continues |

## The GPU memory check

One card must have the memory the default model needs with the document reader beside it: suveryn-core's
`models/manifest.json` gives it (`gpu_memory_mib`, suveryn-tracker#339), and `nvidia-smi` gives each card's.
A smaller card stops the run, naming the card, its memory and the need; with several cards the largest
counts, as the model and the reader were measured on one. A suveryn-core whose manifest gives no number
(older than #339) is said not checked, and the run goes on. The console installer's hardware screen gives
the same verdict, from the same function and the core in the image.

## Network access while provisioning

Provisioning fetches Ubuntu packages and the pinned downloads, so it runs with network access while
the appliance is staged; `--network-mode` describes the installation once it is in use. An
air-gapped appliance gets its LLM files from the signed model bundles on the installer stick (#36),
which the installer copies to `/var/lib/suveryn/bundles`. Provisioning uses a model from a bundle where it is once
every one of its files is in that bundle's folder with the manifest's size and sha256. Without a bundle, the files can come from physical media
with `--models-from <folder>` (a `SUVERYN-MODELS` disk in the web setup), checked the same way. A file that is missing or doesn't match stops provisioning with that
file named; a model is used only when all its files are there. A bundle that has a model but not all of it
right is named with the file that is wrong; a connected appliance then downloads the model instead. On
the read-only system an air-gapped appliance with neither stops.

## Verification

`verify` (also the last step of `install`) checks each service as the gateway will use it:

- **PostgreSQL**: the gateway's role reaches its database, and pgvector is installed.
- **llama-server**: the manifest's models are listed, and the default model answers.
- **The packs**: the directory `gateway.env` names exists and every playbook in it loads with core's
  loader (empty: core's reference playbook only).
- **Keycloak**: ready; through the admin API, realm `suveryn` has sslRequired `all`, theme
  `suveryn` and 180-day events; its discovery, asked as the reverse proxy will ask it (`https` in
  `X-Forwarded-Proto`), gives exactly the issuer the gateway is configured with.
- **The directory**: the gateway's `suveryn-directory` client gets a token and lists the accounts and
  the holders of `suveryn-admin`, as adding a member to a case does.
- **The reader sandbox**: the wrapper is set and the bypass is not; then a fictional one-page PDF is
  uploaded as the gateway's user, through the gateway's own document service, its inbox and the
  sandboxed reader, and must come back read (one page), after which it is deleted. It runs on the
  CPU so the running services keep the GPU; the sandbox path is the same.
- **Word files**: in the same upload, a fictional Word file with a comment must come back read. It needs LibreOffice
  Writer with its Python module (`python3-uno`) and its screens (`libreoffice-uiconfig-writer`); without either,
  `verify` fails.
- **The calculator**: its wrapper is set, and 12% of 412,500 is calculated as the gateway calculates: its user, its
  settings, core's own code, through the sandbox. Without LibreOffice Calc, or without the wrapper, `verify` fails.
- **The gateway**: `/health` reports documents, history and sign-in ready (it reaches Keycloak at
  the public https URL, through the proxy).
- **The proxy** ([`reverse-proxy`](../reverse-proxy/README.md)): TLS 1.2/1.3 with a certificate valid
  for the name and TLS 1.1 refused; http redirects to https; the security headers on the UI, the
  API and Keycloak; `/docs`, `/redoc` and `/openapi.json` answer 404.
- **Sign-in and an upload end to end over https**: a temporary Keycloak user with an authenticator
  app of its own (an OTP credential) signs in through the login page as a browser would, giving the app's
  code when Keycloak asks, so the check passes with two-step required for everyone too, uploads the fictional PDF to `/v1/documents`, sees it read, deletes
  it and signs out; the user is then removed. Making that user needs Keycloak's temporary
  administrator (`KC_BOOTSTRAP_ADMIN_PASSWORD` in `keycloak.env`). On an office's appliance
  `first-boot` deletes it once `verify` has passed and the office has its own administrator (#55);
  from then on `verify` reports this check as not checked. A test machine keeps it.
- **The network mode** is set. Where systemd has the `suveryn-egress` unit (`/etc/systemd/system` on
  an ordinary Ubuntu, `/usr/lib/systemd/system` on the read-only system), the **outgoing-traffic
  check** must pass (`suveryn-network-mode check`: the appliance's own rules are loaded, and addresses
  that are never approved can't be reached). A test machine without the unit, or without systemd,
  reports it as not checked.

Downloads resume: curl retries every error (a connection reset too), each of its three runs continues the partial
file, and a run of `install` after a stop picks it up.

## A test machine's nginx.conf

A test machine's own nginx.conf may not load `/etc/nginx/sites-enabled/` (RunPod's doesn't). A test
machine (`install`, `first-boot --test-machine`, the web setup on a test site) gets the line added, as
Ubuntu has it; an appliance stops instead, since the image's nginx.conf has it; a restore doesn't add it
either.

## Without systemd

A container (the RunPod test pod) has no systemd. `services start` then runs the same units with a
small runner: each `ExecStart` as the unit's `User`, with its `EnvironmentFile`s, logging to
`/var/log/suveryn/<unit>.log`, PIDs in `/run/suveryn`; `status` lists PostgreSQL and nginx with them, and `stop` waits until nginx has quit, so a `start` right after it finds no nginx still exiting. It is for testing only; an appliance runs
systemd, which also applies the units' hardening (`ProtectSystem`, `PrivateTmp`, …) that the runner
doesn't.

## Tests

```bash
python3 -m pytest provision/tests
```

The decisions that need no machine: the GPU licence and memory checks, environment files (a value can't add a
line), the units as the runner reads them, the presets from the manifest (with a suveryn-core checkout, `SUVERYN_CORE`; skipped without), the packs directory (the
current version kept, a new pack's newest linked, a checkout on a test machine only, versions in
order), the test PDF, the pins.
The installation itself is tested by running `install` and `verify` on a test box.
