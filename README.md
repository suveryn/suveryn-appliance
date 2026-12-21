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
| [`bundles`](bundles/README.md) | Signed bundles (models and packs now, system updates later): `suveryn-bundle-release` makes and signs them at Sūveryn Labs (AWS KMS); the appliance checks them with `/usr/lib/suveryn/bundle` |
| [`setup`](setup/README.md) | The web setup on the appliance's side: answers the setup screens (suveryn-core `setup.html`) on the first start, checks and keeps the office's answers, runs provisioning with them and closes setup |
| [`messages`](messages/README.md) | `suveryn-messages`: how the appliance's services (the web setup, the backup service, the clock's helper) say suveryn-core's codes, from the pinned core, and keep no list of their own |
| [`support`](support/README.md) | Support manifests: Sūveryn Labs' signed statement of an appliance's support agreement, checked on the appliance |
| [`provision`](provision/README.md) | `suveryn-provision`: installs and wires up PostgreSQL/pgvector, Keycloak (theme and production realm), llama-server and its models, suveryn-core and the reader sandbox on Ubuntu 26.04 (24.04 for the legacy Packer test image and the RunPod dev pod), then verifies them end to end |
| [`clock`](clock/README.md) | `suveryn-clock`: the clock kept right from the browsers of the people signed in, where no time server does (two-step codes need it), or set by an administrator |
| [`backup`](backup/README.md) | `suveryn-backup`: the nightly backups, encrypted for the office's recovery key, onto a USB disk or a share; the administrator's key test and requests; restoring onto a replacement machine |
| [`docs`](docs/README.md) | Design notes: the appliance's architecture (read-only system, data partition, updates, decisions) and the [first-boot setup](docs/design/first-boot-setup/README.md) |

Related: [suveryn-docs](https://github.com/suveryn/suveryn-docs) (administration), [suveryn-brand](https://github.com/suveryn/suveryn-brand) (the mark, fonts and tokens; the mark is not covered by this repository's licence and is fetched at build time).

## Regression rounds

A regression round tests the appliance against the suveryn-core commit it pins (`provision/versions.json`).

- **Owed:** on core 6decb53, the pin since 21 December 2026 (suveryn-tracker#404, which first named 588750b), with the same third-party pins. New in core since 334d76c: a missed fact is asked for again on its own after a whole read too, so a playbook run can make a few more model calls (#394); Mistral's GPU memory with the spare reader, 25,600 MiB (#393); `presets.py` can fit the prompt cache to the machine's memory, which the appliance doesn't use yet (#140, #396); the spare reader's follow-up (#385); the reference test clock (#377); the handbook audit's fixes (#398) and dead-code leftovers (#400); names in the citation check found by spaCy, whose three language pipelines add about 1.6 GB to the installed core and up to about 2.8 GB of memory in the gateway once all three are loaded (#402); and the Python dependencies upgraded past Aikido's advisories, with torch's CUDA libraries at 13.2 (#405; checked on driver 580 in core's GPU round of 21 December 2026). Besides the complete round, it compares the playbook runs' time per run on both models with 18 December's.
- **Last round passed:** core 334d76c with this repository at cc567c1, 18 December 2026, on a rented VM with an L40S held to 32,171 MiB free (Ubuntu 26.04), the same third-party pins: the founder chose a machine reused from the day's benchmarks. Provisioning and the web setup (after a Try again: the round's own model copies had filled the disk), the appliance in a browser on both models, the spare reader inside the reader's sandbox (it locks itself, takes over for another owner, is continued when stopped, and nothing of a killed reader is left), backups to an SMB share, core's GPU round with the packs on both models, the owner's documents (counts only), several people at once, core's e2e suite, `run-vm-tests` (247 checks), a restore by hand under umask 077 and a restore through the web setup. Passed with findings: #393 and #394. Not run: Qwen4 from a signed bundle (the bundle code unchanged since the round of 13 December), a machine installed under the earlier pins moving to these, a real RTX 5090, and KVM (`run-vm-tests` took 51 minutes without it). suveryn-tracker#386 says what ran and what it found. The round before: core 7150b7d with this repository at 641d180, 14 December 2026 (suveryn-tracker#366).

**The restore on a test VM.** A VM provisioned with `suveryn-provision` keeps its settings in `/etc/suveryn` itself, so its backups hold the databases only, and after a restore elsewhere nobody can sign in ([`backup/suveryn-backup`](backup/suveryn-backup), "Test machines"). Before its setup, give it part of the data partition's layout, on the machine backed up and again on the one restored onto: move `/etc/suveryn`, `/etc/hostname`, `/etc/hosts` and `/etc/nginx/sites-enabled/suveryn` into `/var/lib/suveryn` where [`image/mkosi/mkosi.postinst.chroot`](image/mkosi/mkosi.postinst.chroot) (lines 8–14) puts them, and link each back from `/etc` (for the nginx site, only the link: `image` doesn't make the site, and the setup writes it through the link. Done after the setup, move the site's file itself into `/var/lib/suveryn/nginx`, not the link `sites-enabled` holds: a backup refuses a link there, `backup.link_unsafe`); make `/var/lib/suveryn/network` an empty folder. Leave out the clock, keyboard and network links: a VM needs those as they are. A backup's manifest then lists `etc`, `host`, `network` and `nginx`.

**A rented VM with a public address.** A test machine has no firewall of its own (`--test-machine`): close every port but SSH to the outside before its setup, or the appliance's page, sign-in and API answer the internet.

The PR that moves the pin updates this record, and so does a round when it passes.
