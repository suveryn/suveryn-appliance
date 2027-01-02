# Reader sandbox

suveryn-core reads uploaded PDFs in a separate process (`suveryn_documents.isolation`): the parsers
(pypdfium2, qpdf, Ghostscript, Tesseract, Docling) never run inside the gateway, the reader gets no
secrets in its environment, and it can only answer in JSON. On an appliance this folder adds the
operating-system side (suveryn-tracker#15). Core's calculator runs in the same sandbox, as a user of its own
([below](#the-calculator)):

| File | What |
|---|---|
| `suveryn-reader-sandbox` | The wrapper suveryn-core starts the reader with (`SUVERYN_EXTRACT_WRAPPER`). |
| `provision-reader.sh` | Creates the reader's and the calculator's users, groups and folders, and installs python3-seccomp. Idempotent. |
| `tests/` | Checks the sandbox from the inside (`probe.py`; core's reading of Word and old PowerPoint files, `office_run.py`), as root on Linux. That check runs core's code with a Python that has core's packages: the checkout's own `.venv`, or the one `SUVERYN_CORE_PYTHON` names (CI makes a small one from core's lock). |

## What the sandbox does

- **Its own user**, `suveryn-reader`: it can't read the gateway's secrets file, its work folder or its
  memory (`/proc`). Children (Ghostscript, Tesseract) inherit the user.
- **No network**: a seccomp filter refuses every socket except local (AF_UNIX) ones, so a compromised
  parser can't send a document anywhere. Works without network namespaces, so also in containers.
- **Fewer kernel interfaces**: ptrace, process_vm_*, mount and namespace calls, module loading, kexec,
  bpf, perf events, keyrings, userfaultfd and io_uring are refused; 32-bit entry points kill the
  process.
- **no_new_privs**, no core dumps, umask 077, HOME and TMPDIR in the reader's own folder.
- **It fails closed**: started as anyone but root or its own user (`suveryn-reader`, `suveryn-calculator`), or without python3-seccomp, it
  exits instead of running the reader unsandboxed. The gateway then reports document handling as
  unavailable.

## Setting it up

```bash
sudo reader-sandbox/provision-reader.sh <gateway-user> /var/lib/suveryn/inbox /var/lib/suveryn/reader /var/lib/suveryn/calculator
sudo install -m 0755 reader-sandbox/suveryn-reader-sandbox /opt/suveryn/bin/
```

The gateway's environment:

```bash
SUVERYN_EXTRACT_WRAPPER=/opt/suveryn/bin/suveryn-reader-sandbox
SUVERYN_EXTRACT_INBOX=/var/lib/suveryn/inbox          # owner the gateway, group suveryn-reader, 2750
SUVERYN_EXTRACT_WORK_DIR=/var/lib/suveryn/reader      # owner suveryn-reader, 0700
```

and for the calculator its own setting ([below](#the-calculator)).

**Word files, and old PowerPoint files** (.docx, .docm, .doc; .ppt): suveryn-core opens every Word file with
LibreOffice, which gives its article numbers as Word shows them (suveryn-tracker#442), and makes a .ppt into .pptx
(#293), inside the reader, so inside this sandbox. From Ubuntu's packages: Writer and Impress without a GUI, and two
that Writer's package doesn't bring: `python3-uno`, LibreOffice's Python module, which core asks for the numbers over a
local socket (without it no Word file is read), and `libreoffice-uiconfig-writer` (without it LibreOffice stops on a
Word file with a comment). `suveryn-provision verify` reads a Word file with a comment, so an appliance without either
says so. Core
runs LibreOffice only where it has checked that LibreOffice can't reach a network (suveryn-tracker#297): here every
network socket is refused (the filter refuses every socket but local ones, LibreOffice's children included), so core
runs LibreOffice as it is; no setting is needed. `tests/` shows it with core's own code (`tests/office_run.py`):
inside the sandbox core finds every socket refused, a Word file is read with its numbers and one with a comment too, a
.doc that names a picture on the web is read and nothing is fetched, and a name can't be looked up (the resolver's server is reached by a network socket; the image has no
`libnss-resolve`, the one way to look a name up through a local socket; to confirm on the image in a regression
round). With the filter's socket rule taken out, core runs LibreOffice in a network namespace instead, or, where the
sandbox still refuses one, refuses the file.

A gateway running as root (the dev pod) is enough as is: the wrapper switches to `suveryn-reader`.
A gateway running as its own user needs sudo to start the wrapper as the reader. With the sudoers lines
below, set `SUVERYN_EXTRACT_WRAPPER="sudo -n -u suveryn-reader /opt/suveryn/bin/suveryn-reader-sandbox"`
([`provision/suveryn-provision`](../provision/README.md) does both):

```text
Defaults>suveryn-reader env_keep += "HF_HOME SUVERYN_EXTRACT_WORK_DIR SUVERYN_OCR_JOBS CUDA_VISIBLE_DEVICES"
<gateway-user> ALL=(suveryn-reader) NOPASSWD: /opt/suveryn/bin/suveryn-reader-sandbox *
<gateway-user> ALL=(suveryn-calculator) NOPASSWD: /opt/suveryn/bin/suveryn-reader-sandbox *
```

`env_keep` keeps exactly the variables the reader needs, for that one target user. There is no
`!requiretty` line: Ubuntu's sudo never asks for a terminal, and 26.04's sudo-rs refuses the setting (#57). sudo refuses
`--preserve-env=…` without the `SETENV` tag, and `SETENV` would let the gateway pass the reader any
variable, so neither is used.

This sudo route is tested by `suveryn-provision verify` ([`provision`](../provision/README.md)), on a machine provisioned with a gateway running as its own user: a PDF is read through it, and `tests/probe.py`, started exactly as the gateway starts the reader, must find itself running as `suveryn-reader` without network sockets, unable to read the gateway's secrets, without ptrace or a way to root, under seccomp and no_new_privs. The same probe runs as the calculator, and a calculation is made as the gateway makes one. `verify` found that sudo refused `--preserve-env` (hence `env_keep` above).

The code the reader runs (suveryn-core's virtual environment), the model cache (`HF_HOME`) and the
GPU devices must be readable by `suveryn-reader`; nothing under a 0700 home folder.

## The calculator

An answer's calculations are made by LibreOffice Calc (core's `spreadsheet.py`), a fresh one each time. The gateway
starts it through this same wrapper (suveryn-tracker#440), as **`suveryn-calculator`**, with a folder of its own. The
setting is in the gateway's unit ([`suveryn-gateway.service`](../provision/systemd/suveryn-gateway.service)), so it holds
with a restored `gateway.env` from before it too:

```bash
SUVERYN_CALCULATOR_WRAPPER="sudo -n -u suveryn-calculator /opt/suveryn/bin/suveryn-reader-sandbox --user suveryn-calculator --work /var/lib/suveryn/calculator"
```

- **Not the reader's user**, so a reader taken over by a bad file can't read or change a calculation: another
  user's files, processes and memory are closed to it, and the calculator's folder is 0700. `tests/` tries each. What it
  can still do is stop calculations from being made: by using up the processor and memory, or by taking the name of the
  local socket LibreOffice opens in the shared `/tmp`. The answer then says that the calculator isn't working; the log's
  "is Calc installed?" is the wrong hint in that case.
- **`--user` and `--work`** say the user and the folder in the command, since sudo passes nothing of the environment on
  to it. A mistake in them stops the calculator; it never runs it without the sandbox.

## Keeping the parsers patched

Ghostscript, Tesseract and qpdf come from Ubuntu's packages. The read-only system has no apt and
no unattended-upgrades: their security fixes come as sūveryn updates, a new system built with
Ubuntu's fixed packages (decision D3 in [`docs/design/appliance-architecture.md`](../docs/design/appliance-architecture.md), #40).
On an ordinary Ubuntu (the Packer test image) unattended-upgrades applies them. The Python parsers
(pypdfium2, pikepdf, Docling) are pinned in suveryn-core's `uv.lock` and updated with it.

## Tested

On the dev pod (Ubuntu 24.04 container, RTX 4090), with the real gateway, Docling and OCR, 2026-10-11:

- a born-digital, a scanned and a scanned-and-signed fictional deed were all read through the sandbox;
- during processing, the reader and its Tesseract processes ran as `suveryn-reader`, with seccomp and
  no_new_privs, and even root could not read their environment;
- afterwards, the inbox was empty and no intermediate files were left in the gateway's folder.

`tests/` checks the rest from inside the sandbox: no network sockets, no ptrace, unshare or io_uring,
no access to a 0600 secrets file or to `/root`, no way back to root, children sandboxed too, and the
refusals.

**Limit on the dev pod:** `/workspace` is a network volume that ignores file permissions, so the dev
secrets there (`keycloak-dev.env`) are readable by every user, the reader included. On an appliance,
secrets live on a normal file system in a 0600 file.
