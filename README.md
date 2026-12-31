# suveryn-appliance

Website: [suveryn.com](https://www.suveryn.com)

OS image build, hardening and first-boot provisioning for sūveryn appliances, including the runtime services [suveryn-core](https://github.com/suveryn/suveryn-core) depends on but doesn't bundle: PostgreSQL with pgvector, Keycloak and the model server. Licensed under Apache-2.0 ([LICENSE](LICENSE)).

| Folder | Contents |
|---|---|
| [`keycloak/theme`](keycloak/theme/README.md) | The sūveryn Keycloak theme: login pages, account console and emails |
| [`keycloak/realm`](keycloak/realm/README.md) | The production realm, built from suveryn-core's development realm, and Keycloak's production configuration |
| [`reader-sandbox`](reader-sandbox/README.md) | Runs suveryn-core's PDF reader, and its calculator, each as its own user, without network, under seccomp |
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

- **Owed:** a complete round on core c1d75cb (suveryn-tracker#440), the pin. New in it for the appliance: an answer's calculations, made by LibreOffice Calc in the sandbox (`verify` checks them). Left from earlier pins: the playbook runs' time per run on both models compared with 18 December's.
- **Last round passed:** core 679d4c1 with this repository at de44e06, 26 December 2026, on a rented VM with an RTX A6000 (46,068 MiB; Ubuntu 26.04), the same third-party pins. Passed with findings, the founder's verdict; suveryn-tracker#417 holds the report. A complete round: provisioning and the real web setup with `verify` (19 checks), the appliance in a browser (walk A on both models, 19 of 20, the miss a known fault of the script; walk B on Qwen4), the spare reader's sandbox checks, backups to a share with the scheduled one, a restore through the web setup onto the wiped machine, `run-vm-tests` (247 checks), GPU memory with the card held to a 32 GB card's free memory (at most 28,226 MiB on the appliance; 28,917 in core's own round), core's GPU round with the packs on both models, the owner's documents (counts only), and several people at once, up to eight on long documents with the card held. Findings: answers on the owner's questions that missed a check (Qwen4 5 of 65, Mistral 3); documents are read one after another, so eight people's long documents took 27 minutes, and the round's test, which waits 15 minutes, fails there until its wait is raised (#409); two run specs still expect "read in part" (#409); Mistral made a sum itself once (#403); after a restore the Backups page said the backup service never ran (#418, fixed in core after this pin). Not run: several people on the short deed and walk B with Mistral, a restore by hand, core's e2e suite on the VM, the outgoing-traffic allow-list, Qwen4 from a signed bundle, a machine moving from earlier pins, a real RTX 5090, KVM. The round before: core 6decb53 with this repository at fd9136b, 21 December 2026 (suveryn-tracker#404); before that, core 334d76c at cc567c1, 18 December 2026 (suveryn-tracker#386).

**The restore on a test VM.** A VM provisioned with `suveryn-provision` keeps its settings in `/etc/suveryn` itself, so its backups hold the databases only, and after a restore elsewhere nobody can sign in ([`backup/suveryn-backup`](backup/suveryn-backup), "Test machines"). Before its setup, give it part of the data partition's layout, on the machine backed up and again on the one restored onto: move `/etc/suveryn`, `/etc/hostname`, `/etc/hosts` and `/etc/nginx/sites-enabled/suveryn` into `/var/lib/suveryn` where [`image/mkosi/mkosi.postinst.chroot`](image/mkosi/mkosi.postinst.chroot) (lines 8–14) puts them, and link each back from `/etc` (for the nginx site, only the link: `image` doesn't make the site, and the setup writes it through the link. Done after the setup, move the site's file itself into `/var/lib/suveryn/nginx`, not the link `sites-enabled` holds: a backup refuses a link there, `backup.link_unsafe`); make `/var/lib/suveryn/network` an empty folder. Leave out the clock, keyboard and network links: a VM needs those as they are. A backup's manifest then lists `etc`, `host`, `network` and `nginx`.

**A rented VM with a public address.** A test machine has no firewall of its own (`--test-machine`): close every port but SSH to the outside before its setup, or the appliance's page, sign-in and API answer the internet.

The PR that moves the pin updates this record, and so does a round when it passes.
