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

- Python ≥ 3.8
- `git` and `pip`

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
