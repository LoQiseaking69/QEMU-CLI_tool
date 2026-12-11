# QEMU CLI VM Toolkit
___

A robust, interactive CLI toolkit for managing QEMU/KVM virtual machines.
Create disks, boot from ISO, manage snapshots, import OVA files, and more —
all from a single menu or as shell functions.

---

## Features

- Create and manage QCOW2 VM disk images.
- Boot VMs from ISO or pre-installed disks.
- Rescue-boot a VM using an ISO.
- Take, list, and revert snapshots.
- Import and boot OVA files directly (VMDK → QCOW2 conversion).
- Delete VMs and inspect disk images.
- Interactive CLI menu **and** direct shell functions.
- Automatic KVM detection with graceful software-emulation fallback.
- Modern `virtio-net` networking enabled by default.
- Configurable RAM, CPU cores, and storage directory per session.
- Input validation for names, sizes, RAM, and CPU values.
- Coloured output for clear feedback.

---

## Quick Start

### Option A — Standalone installer (recommended)

Download and run **`install-qemu-cli.sh`** from anywhere. It clones the
repository into a temporary directory, installs the toolkit as a pip package,
and cleans up automatically.

```bash
curl -fsSL https://raw.githubusercontent.com/LoQiseaking69/QEMU-CLI_tool/main/install-qemu-cli.sh -o install-qemu-cli.sh
chmod +x install-qemu-cli.sh
./install-qemu-cli.sh
```

> **Prerequisites:** `git`, `python3`, and `pip` must be available on the system.

After installation the **`qemu-cli`** command is available system-wide
(or inside the active virtualenv):

```bash
qemu-cli              # interactive menu
qemu-cli --help       # show help
qemu-cli --install    # install QEMU/KVM system dependencies
```

### Option B — pip install from a local clone

```bash
git clone https://github.com/LoQiseaking69/QEMU-CLI_tool.git
cd QEMU-CLI_tool
pip install .
qemu-cli
```

### Option C — Run the script directly (no pip)

```bash
git clone https://github.com/LoQiseaking69/QEMU-CLI_tool.git
cd QEMU-CLI_tool
chmod +x qemu-set.sh
./qemu-set.sh --install   # one-time: install QEMU/KVM system packages
./qemu-set.sh             # launch the interactive menu
```

The `--install` flag updates packages and installs QEMU/KVM, libvirt,
bridge-utils, 7-zip, and related tools. No installation step is run
unless you explicitly pass `--install`.

---

## CLI Commands

These functions are defined inside the script and available from the
interactive menu or when the script is sourced (`source qemu-set.sh`).

| Command | Description |
| ----------------------------------------- | ---------------------------------------- |
| `newdisk <name> <sizeGB>` | Create a new QCOW2 disk |
| `bootiso <vm> <iso> <sizeGB> [RAM] [CPU]` | Create disk + boot ISO installer |
| `runvm <vm> [RAM] [CPU]` | Boot an installed VM |
| `rescuevm <vm> <iso> [RAM] [CPU]` | Boot VM with rescue ISO attached |
| `create_snap <vm> <snapname>` | Create a snapshot |
| `listsnap <vm>` | List snapshots |
| `revertsnap <vm> <snapname>` | Revert to a snapshot |
| `deletevm <vm>` | Delete a VM disk (with confirmation) |
| `vminfo <vm>` | Show disk info (format, size, snapshots) |
| `listvms` | List all VM disks |
| `ova_run <path-to-ova>` | Import and boot an OVA file |
| `qemu_help` | Display help and examples |

> **Defaults:** RAM = 2048 MB, CPU = 2 cores.

---

## Examples

```bash
# Create a new VM disk
newdisk testvm 15

# Boot an ISO installer
bootiso ubuntu-vm ubuntu-22.04.iso 20 4096 4

# Boot an existing VM
runvm ubuntu-vm 4096 4

# Rescue boot with ISO
rescuevm ubuntu-vm ubuntu.iso

# Snapshot operations
create_snap ubuntu-vm before-update
listsnap ubuntu-vm
revertsnap ubuntu-vm before-update

# Inspect or delete a VM
vminfo ubuntu-vm
deletevm old-vm

# List all VMs
listvms

# Import and boot OVA
ova_run ~/Downloads/Parrot-security.ova
```

---

## Configuration

| Variable | Default | Purpose |
| -------------- | ---------- | --------------------------------- |
| `QEMU_VM_DIR` | `~/VMs` | Directory for VM disk images |

Set `QEMU_VM_DIR` before running the script to change where disks are stored:

```bash
export QEMU_VM_DIR=/mnt/data/VMs
./qemu-set.sh
```

---

## OVA Support

- Extracts `.ova` archives using `7z` or `bsdtar`.
- Converts the `.vmdk` disk inside the OVA to QCOW2 format.
- Boots the imported VM automatically.
- Temporary extraction files are cleaned up even if conversion fails.

---

## Requirements

- Linux (Debian/Ubuntu recommended)
- QEMU/KVM (`qemu-system-x86_64`)
- Sufficient RAM and disk space for VMs
- Optional: `virt-manager` for GUI management

For the pip-based install methods (Options A & B):

- Python ≥ 3.9 (`aiohttp` for the agent)
- `git` and `pip`

---

## Instance engine & agent (v2)

Version 2 adds a non-interactive engine for **disposable instances**: each one
boots from a read-only base image through a private copy-on-write overlay, has
a serial console socket and a QMP control socket, and is torn down when its
TTL runs out. The interactive menu above is unchanged.

LoQi uses this (through the agent) to spawn **SephOS** and **Tulpa** sandboxes:
issue reproduction VMs, developer VMs, and try-before-you-buy board emulation.

```bash
pip install '.[agent]'

qemu-cli profiles                       # what can boot, and what is installed
qemu-cli vm create tulpa-repro --ttl 3600 --ssh-key ~/.ssh/id_ed25519.pub
qemu-cli vm list
qemu-cli vm console <id>                # Ctrl-] detaches
qemu-cli vm destroy <id>
qemu-cli vm reap                        # kill expired / dead instances
```

### Built-in profiles

| Profile          | Arch / machine          | Boot                       | Network default |
| ---------------- | ----------------------- | -------------------------- | --------------- |
| `sephos-track-a` | x86_64 / q35            | live ISO (or qcow2 + cloud-init) | user      |
| `sephos-track-b` | x86_64 / q35            | Tulpa kernel ISO, `isa-debug-exit` | none    |
| `sephos-zynq`    | arm / `xilinx-zynq-a9`  | uImage + DTB + SD rootfs   | restricted      |
| `tulpa-dev`      | x86_64 / q35            | SephOS live (or qcow2 + cloud-init) | user   |
| `tulpa-repro`    | x86_64 / q35            | same image, no egress      | restricted      |

Put the images in `QEMU_VM_DIR` (names in the table in `vmctl.py`), or override
paths and add your own boards in `$QEMU_CLI_STATE_DIR/profiles.json` — see
`deploy/profiles.example.json`. Network modes: `none` (no NIC), `restricted`
(QEMU user net with `restrict=on`: no outbound traffic, only the SSH port
forward), `user` (NAT to the internet).

KVM is used when `/dev/kvm` is writable and the guest arch matches the host;
otherwise TCG emulation (how `sephos-zynq` always runs).

### Agent

```bash
export QEMU_AGENT_TOKEN=$(openssl rand -hex 32)
qemu-cli agent serve --host 0.0.0.0 --port 8787 --tls-cert tls.crt --tls-key tls.key
```

| Method | Path                         | Purpose                                |
| ------ | ---------------------------- | -------------------------------------- |
| GET    | `/v1/health`                 | Host summary (unauthenticated)         |
| GET    | `/v1/profiles`               | Profiles + install status              |
| GET    | `/v1/instances`              | Live instances                         |
| POST   | `/v1/instances`              | Boot (idempotent on `id`)              |
| GET    | `/v1/instances/{id}`         | One instance                           |
| DELETE | `/v1/instances/{id}`         | Tear down                              |
| GET    | `/v1/instances/{id}/console` | WebSocket ⇄ serial console (binary)    |

Every route but `/v1/health` needs `Authorization: Bearer $QEMU_AGENT_TOKEN`.
Admission limits: `QEMU_AGENT_MAX_INSTANCES` (8), `QEMU_AGENT_MAX_MEMORY_MIB`
(75 % of RAM), `QEMU_AGENT_MAX_CPUS`, `QEMU_AGENT_MAX_TTL` (86400). A systemd
unit is in `deploy/qemu-agent.service`.

In LoQi set `INSTANCES_PROVIDER=hybrid` (or `qemu`), `INSTANCES_QEMU_AGENT_URL`
and `INSTANCES_QEMU_AGENT_TOKEN`.

### Container (Railway, Fly, any Docker host)

The `Dockerfile` runs the agent with QEMU, using KVM when `/dev/kvm` is passed
in and software emulation (TCG) otherwise, which is how it runs on Railway.
Mount a volume at `/data` (images in `/data/vms`, instance state in
`/data/state`) and set `QEMU_AGENT_TOKEN`. When a SephOS Track A image is
configured (below), `tulpa-dev` and `tulpa-repro` boot that same Tulpa build of
SephOS: internet for `tulpa-dev`, no egress for `tulpa-repro`. Without one, the
entrypoint fetches the Ubuntu 24.04 minimal cloud image (checksum-verified) as
their base, unless `QEMU_AGENT_FETCH_TULPA_BASE=0`.
Cloud-init sandboxes get a passwordless-sudo `dev` user with serial-console
autologin, so the LoQi terminal opens straight into a shell.

**SephOS images (the Tulpa builds):** set `SEPHOS_TRACKA_ISO_URL` /
`SEPHOS_TRACKA_ISO_SHA256` for the Track A live ISO and `SEPHOS_TRACKB_ISO_URL` /
`SEPHOS_TRACKB_ISO_SHA256` for the Track B kernel ISO (the kernel written in
Tulpa), plus `SEPHOS_ISO_AUTH_TOKEN` for a private GitHub release asset. A URL
value may list several part URLs, joined in order. The current images are on the
Seph-OS branch `images/sephos-tulpa-2026.12.10`. Track B is linked as
`sephos-track-b.iso`, which the built-in profile boots from GRUB. For Track A, the
entrypoint downloads and verifies the ISO, then
`qemu_cli_tool.liveiso` reads its GRUB config, picks the plain live entry (not
the self-test), extracts the kernel and initrd, and writes a `sephos-track-a`
profile that boots them directly with a serial console, keeping the ISO as the
live root. Nothing is installed if the checksum doesn't match.

The agent binds `::` (dual-stack, for IPv6-only private networks) and falls
back to `0.0.0.0` when IPv6 is unavailable.

**Console scrollback:** each instance's serial output is also written to
`console.log` in its state directory, and a console that attaches later first
receives the last 64 KiB. Without it, output printed before anyone connected
(the Track B kernel prints its boot report once and halts) would never appear.

### Tests

```bash
pip install '.[test]' && pytest
```

The suite uses fake `qemu-system-*` / `qemu-img` binaries, so it runs without
QEMU or KVM.

---

## Uninstalling

If installed via pip (Options A or B):

```bash
pip uninstall qemu-cli-tool
```

---

## Notes

- KVM is auto-detected; if `/dev/kvm` is not accessible, VMs fall back to
  software emulation with a warning.
- All variables are quoted and validated — the script is ShellCheck-clean.
- The interactive menu no longer shadows function names with `read` variables.
- `set -e` has been replaced with `set -o pipefail` so the interactive loop
  does not exit on the first non-zero return.

---
