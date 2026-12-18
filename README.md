# suveryn-appliance

Website: [suveryn.com](https://www.suveryn.com)

OS image build, hardening and first-boot provisioning for sūveryn appliances, including the runtime services [suveryn-core](https://github.com/suveryn/suveryn-core) depends on but doesn't bundle: PostgreSQL with pgvector, Keycloak and the model server. Licensed under Apache-2.0 ([LICENSE](LICENSE)).

| Folder | Contents |
|---|---|
| [`keycloak/theme`](keycloak/theme/README.md) | The sūveryn Keycloak theme: login pages, account console and emails |
| [`keycloak/realm`](keycloak/realm/README.md) | The production realm, built from suveryn-core's development realm, and Keycloak's production configuration |
| [`reader-sandbox`](reader-sandbox/README.md) | Runs suveryn-core's PDF reader as its own user, without network, under seccomp |
| [`network-mode`](network-mode/README.md) | The installation's network mode (`connected`, with approved destinations only or all outgoing traffic, or `air-gapped`), in `/etc/suveryn/network-mode.env`, readable by any component and enforced by the appliance's own outgoing rules and resolver; with the outgoing-traffic check |
| [`reverse-proxy`](reverse-proxy/README.md) | nginx: one https origin for the chat UI, the gateway and Keycloak; TLS 1.2/1.3; strict security headers |
| [`image`](image/README.md) | The two image builds: an index |
| [`image/packer`](image/packer/README.md) | The legacy Packer test image: unencrypted, fictional documents only (when it goes: [`image/mkosi`](image/mkosi/README.md)) |
| [`image/mkosi`](image/mkosi/README.md) | The appliance image: the read-only, verified system of the approved design (mkosi, Ubuntu 26.04): slot A with dm-verity, the boot file, the disk's partition definitions, `/var` on the data partition; tested in a virtual machine |
| [`bundles`](bundles/README.md) | Signed bundles (models now, system updates later): `suveryn-bundle-release` makes and signs them at Sūveryn Labs (AWS KMS); the appliance checks them with `/usr/lib/suveryn/bundle` |
| [`setup`](setup/README.md) | The web setup on the appliance's side: answers the setup screens (suveryn-core `setup.html`) on the first start, checks and keeps the office's answers, runs provisioning with them and closes setup |
| [`messages`](messages/README.md) | `suveryn-messages`: how the appliance's services (the web setup, the backup service, the clock's helper) say suveryn-core's codes, from the pinned core, and keep no list of their own |
| [`support`](support/README.md) | Support manifests: Sūveryn Labs' signed statement of an appliance's support agreement, checked on the appliance |
| [`provision`](provision/README.md) | `suveryn-provision`: installs and wires up PostgreSQL/pgvector, Keycloak (theme and production realm), llama-server and its models, suveryn-core and the reader sandbox on Ubuntu 26.04 (24.04 for the legacy Packer test image and the RunPod dev pod), then verifies them end to end |
| [`clock`](clock/README.md) | `suveryn-clock`: the clock kept right from the browsers of the people signed in, where no time server does (two-step codes need it), or set by an administrator |
| [`backup`](backup/README.md) | `suveryn-backup`: the nightly backups, encrypted for the office's recovery key, onto a USB disk or a share; the administrator's key test and requests; restoring onto a replacement machine |
| [`docs`](docs/README.md) | Design notes: the appliance's architecture (read-only system, data partition, updates, decisions) and the [first-boot setup](docs/design/first-boot-setup/README.md) |

Related: [suveryn-docs](https://github.com/suveryn/suveryn-docs) (installation and administration), [suveryn-brand](https://github.com/suveryn/suveryn-brand) (the mark, fonts and tokens; the mark is not covered by this repository's licence and is fetched at build time).

## Regression rounds

A regression round tests the appliance against the suveryn-core commit it pins (`provision/versions.json`).

- **Owed:** on core 334d76c, the pin since 18 December 2026 (suveryn-tracker#386), with the same third-party pins. New in core since 7150b7d: the answer's language and a second language in one question (#371, #375), the citation check (#373), sentence-final amounts (#379), made-up file names (#378), standard identifiers checked by python-stdnum (#100), dates with a word glued on (#384), thinking switched by `--reasoning off` (#369), Qwen4's GPU memory at 28,672 MiB (#368, #385), and a spare document reader started ahead, so two readers run at once in the reader's sandbox (#385). The round checks the spare reader inside the sandbox: it locks itself before the working reader gets a document, takes over for another owner, and nothing of a killed reader is left running.
- **Last round passed:** core 7150b7d with this repository at 641d180, 14 December 2026, on a rented VM with an RTX A6000 held to about 32.5 GB (Ubuntu 26.04), the same third-party pins. The image and the web setup with the real first boot, the appliance in a browser on both models, backups to an SMB share, core's GPU round with the packs on both models, the owner's documents (counts only), several people at once, core's e2e suite, `run-vm-tests`, a restore through the web setup (#366 holds) and a restore by hand under umask 077. Passed with findings, now fixed or open as their own issues: #371, #372, #373, #374. Not run: a machine installed under the earlier pins moving to these, and a real RTX 5090. suveryn-tracker#366 says what ran and what it found. The round before: core ec24d80 with this repository at 3439e56, 13 December 2026 (suveryn-tracker#337).

**The restore on a test VM.** A VM provisioned with `suveryn-provision` keeps its settings in `/etc/suveryn` itself, so its backups hold the databases only, and after a restore elsewhere nobody can sign in ([`backup/suveryn-backup`](backup/suveryn-backup), "Test machines"). Before its setup, give it part of the data partition's layout, on the machine backed up and again on the one restored onto: move `/etc/suveryn`, `/etc/hostname`, `/etc/hosts` and `/etc/nginx/sites-enabled/suveryn` into `/var/lib/suveryn` where [`image/mkosi/mkosi.postinst.chroot`](image/mkosi/mkosi.postinst.chroot) (lines 8–14) puts them, and link each back from `/etc` (for the nginx site, only the link: `image` doesn't make the site); make `/var/lib/suveryn/network` an empty folder. Leave out the clock, keyboard and network links: a VM needs those as they are. A backup's manifest then lists `etc`, `host`, `network` and `nginx`.

**A rented VM with a public address.** A test machine has no firewall of its own (`--test-machine`): close every port but SSH to the outside before its setup, or the appliance's page, sign-in and API answer the internet.

The PR that moves the pin updates this record, and so does a round when it passes.
