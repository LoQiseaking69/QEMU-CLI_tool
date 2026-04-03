#!/usr/bin/env bash
# qemu-set.sh
# Complete QEMU/KVM CLI toolkit with interactive menu, networking,
# snapshots, flexible VM configs, and robust OVA import.

set -o pipefail

# ── Colour helpers (disabled when stdout is not a terminal) ──────────
if [[ -t 1 ]]; then
    RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
    CYAN='\033[0;36m'; BOLD='\033[1m'; RESET='\033[0m'
else
    RED=''; GREEN=''; YELLOW=''; CYAN=''; BOLD=''; RESET=''
fi

info()  { printf '%b[*]%b %s\n' "$CYAN" "$RESET" "$*"; }
ok()    { printf '%b[✔]%b %s\n' "$GREEN" "$RESET" "$*"; }
warn()  { printf '%b[!]%b %s\n' "$YELLOW" "$RESET" "$*" >&2; }
err()   { printf '%b[✘]%b %s\n' "$RED" "$RESET" "$*" >&2; }

# ── VM Directory ─────────────────────────────────────────────────────
VM_DIR="${QEMU_VM_DIR:-$HOME/VMs}"
mkdir -p "$VM_DIR"

# ── KVM detection ────────────────────────────────────────────────────
KVM_FLAG=()
if [[ -r /dev/kvm ]]; then
    KVM_FLAG=(-enable-kvm)
else
    warn "KVM not available — VMs will run without hardware acceleration."
fi

# ── Input validation helpers ─────────────────────────────────────────
validate_name() {
    local name="$1" label="${2:-Name}"
    if [[ -z "$name" ]]; then
        err "$label must not be empty."
        return 1
    fi
    if [[ "$name" =~ [/[:cntrl:]] || "$name" == .* ]]; then
        err "$label contains invalid characters (no slashes, control chars, or leading dots)."
        return 1
    fi
    return 0
}

validate_positive_int() {
    local val="$1" label="${2:-Value}"
    if ! [[ "$val" =~ ^[1-9][0-9]*$ ]]; then
        err "$label must be a positive integer (got: '$val')."
        return 1
    fi
    return 0
}

require_disk() {
    local vm="$1"
    if [[ ! -f "$VM_DIR/$vm.img" ]]; then
        err "Disk image not found: $VM_DIR/$vm.img"
        return 1
    fi
    return 0
}

# ── Installation (only when invoked with --install) ──────────────────
do_install() {
    info "Updating packages..."
    sudo apt-get update -y

    info "Installing QEMU/KVM and dependencies..."
    sudo apt-get install -y \
        qemu-kvm qemu-utils virt-manager \
        libvirt-daemon-system libvirt-clients \
        bridge-utils tar p7zip-full libarchive-tools

    info "Verifying install..."
    if qemu-system-x86_64 --version; then
        ok "QEMU installed successfully."
    else
        err "QEMU installation failed."
        exit 1
    fi
}

# ── VM Functions ─────────────────────────────────────────────────────

newdisk() {
    local name="$1" size="$2"
    [[ -z "$name" || -z "$size" ]] && { echo "Usage: newdisk <name> <sizeGB>"; return 1; }
    validate_name "$name" "Disk name" || return 1
    validate_positive_int "$size" "Disk size" || return 1

    if [[ -f "$VM_DIR/$name.img" ]]; then
        err "Disk already exists: $VM_DIR/$name.img"
        return 1
    fi

    qemu-img create -f qcow2 "$VM_DIR/$name.img" "${size}G"
    ok "Disk $name.img created in $VM_DIR ($size GB)"
}

bootiso() {
    local vm="$1" isopath="$2" size="$3" ram="${4:-2048}" cpu="${5:-2}"
    [[ -z "$vm" || -z "$isopath" || -z "$size" ]] && {
        echo "Usage: bootiso <vmname> <iso> <sizeGB> [RAM_MB] [CPU_CORES]"
        return 1
    }
    validate_name "$vm" "VM name"            || return 1
    validate_positive_int "$size" "Disk size" || return 1
    validate_positive_int "$ram" "RAM"        || return 1
    validate_positive_int "$cpu" "CPU cores"  || return 1

    if [[ ! -f "$isopath" ]]; then
        err "ISO file not found: $isopath"
        return 1
    fi

    # Create disk only if it does not already exist
    if [[ ! -f "$VM_DIR/$vm.img" ]]; then
        qemu-img create -f qcow2 "$VM_DIR/$vm.img" "${size}G" || return 1
    else
        warn "Disk $VM_DIR/$vm.img already exists — reusing."
    fi

    info "Booting $vm from ISO..."
    qemu-system-x86_64 "${KVM_FLAG[@]}" \
        -m "$ram" -smp "$cpu" \
        -drive file="$VM_DIR/$vm.img",format=qcow2 \
        -cdrom "$isopath" -boot d \
        -netdev user,id=net0 -device virtio-net-pci,netdev=net0
}

runvm() {
    local vm="$1" ram="${2:-2048}" cpu="${3:-2}"
    [[ -z "$vm" ]] && { echo "Usage: runvm <vmname> [RAM_MB] [CPU_CORES]"; return 1; }
    validate_name "$vm" "VM name"           || return 1
    validate_positive_int "$ram" "RAM"       || return 1
    validate_positive_int "$cpu" "CPU cores" || return 1
    require_disk "$vm"                       || return 1

    info "Booting $vm..."
    qemu-system-x86_64 "${KVM_FLAG[@]}" \
        -m "$ram" -smp "$cpu" \
        -drive file="$VM_DIR/$vm.img",format=qcow2 \
        -boot c \
        -netdev user,id=net0 -device virtio-net-pci,netdev=net0
}

rescuevm() {
    local vm="$1" isopath="$2" ram="${3:-2048}" cpu="${4:-2}"
    [[ -z "$vm" || -z "$isopath" ]] && {
        echo "Usage: rescuevm <vmname> <iso> [RAM_MB] [CPU_CORES]"
        return 1
    }
    validate_name "$vm" "VM name"           || return 1
    validate_positive_int "$ram" "RAM"       || return 1
    validate_positive_int "$cpu" "CPU cores" || return 1
    require_disk "$vm"                       || return 1

    if [[ ! -f "$isopath" ]]; then
        err "ISO file not found: $isopath"
        return 1
    fi

    info "Rescue-booting $vm with ISO..."
    qemu-system-x86_64 "${KVM_FLAG[@]}" \
        -m "$ram" -smp "$cpu" \
        -drive file="$VM_DIR/$vm.img",format=qcow2 \
        -cdrom "$isopath" -boot d \
        -netdev user,id=net0 -device virtio-net-pci,netdev=net0
}

create_snap() {
    local vm="$1" snapname="$2"
    [[ -z "$vm" || -z "$snapname" ]] && { echo "Usage: create_snap <vmname> <snapname>"; return 1; }
    validate_name "$vm" "VM name"           || return 1
    validate_name "$snapname" "Snap name"   || return 1
    require_disk "$vm"                       || return 1

    qemu-img snapshot -c "$snapname" "$VM_DIR/$vm.img"
    ok "Snapshot '$snapname' created for $vm."
}

listsnap() {
    local vm="$1"
    [[ -z "$vm" ]] && { echo "Usage: listsnap <vmname>"; return 1; }
    validate_name "$vm" "VM name" || return 1
    require_disk "$vm"             || return 1

    qemu-img snapshot -l "$VM_DIR/$vm.img"
}

revertsnap() {
    local vm="$1" snapname="$2"
    [[ -z "$vm" || -z "$snapname" ]] && { echo "Usage: revertsnap <vmname> <snapname>"; return 1; }
    validate_name "$vm" "VM name"           || return 1
    validate_name "$snapname" "Snap name"   || return 1
    require_disk "$vm"                       || return 1

    qemu-img snapshot -a "$snapname" "$VM_DIR/$vm.img"
    ok "Snapshot '$snapname' applied to $vm."
}

deletevm() {
    local vm="$1"
    [[ -z "$vm" ]] && { echo "Usage: deletevm <vmname>"; return 1; }
    validate_name "$vm" "VM name" || return 1
    require_disk "$vm"             || return 1

    read -r -p "Delete $VM_DIR/$vm.img? This cannot be undone. [y/N] " confirm
    if [[ "$confirm" =~ ^[Yy]$ ]]; then
        rm -- "$VM_DIR/$vm.img"
        ok "Deleted $vm.img."
    else
        info "Aborted."
    fi
}

vminfo() {
    local vm="$1"
    [[ -z "$vm" ]] && { echo "Usage: vminfo <vmname>"; return 1; }
    validate_name "$vm" "VM name" || return 1
    require_disk "$vm"             || return 1

    qemu-img info "$VM_DIR/$vm.img"
}

listvms() {
    if [[ -z "$(ls -A "$VM_DIR" 2>/dev/null)" ]]; then
        warn "No VM disks found in $VM_DIR."
    else
        ls -lh "$VM_DIR"
    fi
}

# ── OVA Importer ─────────────────────────────────────────────────────

ova_run() {
    local ova_path="$1"
    [[ -z "$ova_path" ]] && { echo "Usage: ova_run <path-to-ova>"; return 1; }

    if [[ ! -f "$ova_path" ]]; then
        err "OVA file not found: $ova_path"
        return 1
    fi

    local tmp_dir
    tmp_dir=$(mktemp -d)
    # Ensure temp directory is always cleaned up
    trap 'rm -rf -- "$tmp_dir"' RETURN

    info "Extracting $ova_path to $tmp_dir..."

    if command -v 7z >/dev/null 2>&1; then
        7z x "$ova_path" -o"$tmp_dir"
    elif command -v bsdtar >/dev/null 2>&1; then
        bsdtar -xf "$ova_path" -C "$tmp_dir"
    else
        err "Neither 7z nor bsdtar found — cannot extract OVA."
        return 1
    fi

    local vmdk
    vmdk=$(find "$tmp_dir" -type f -name '*.vmdk' | head -n1)
    if [[ -z "$vmdk" ]]; then
        err "No VMDK found inside OVA."
        return 1
    fi

    local vm_name
    vm_name=$(basename "$ova_path" .ova)
    validate_name "$vm_name" "Derived VM name" || return 1

    if [[ -f "$VM_DIR/$vm_name.img" ]]; then
        err "Disk $VM_DIR/$vm_name.img already exists. Remove it first or rename."
        return 1
    fi

    info "Converting VMDK → QCOW2 at $VM_DIR/$vm_name.img..."
    qemu-img convert -f vmdk "$vmdk" -O qcow2 "$VM_DIR/$vm_name.img"

    ok "Import complete."
    info "Booting $vm_name..."
    runvm "$vm_name"
}

# ── Help ─────────────────────────────────────────────────────────────

qemu_help() {
    cat <<'EOF'

QEMU CLI Toolkit — Help
──────────────────────────────────────────────────────
  newdisk   <name> <sizeGB>                 Create a new QCOW2 disk
  bootiso   <vm> <iso> <sizeGB> [RAM] [CPU] Create disk + boot ISO installer
  runvm     <vm> [RAM] [CPU]                Boot an installed VM
  rescuevm  <vm> <iso> [RAM] [CPU]          Boot VM with rescue ISO attached
  create_snap <vm> <snapname>               Create a snapshot
  listsnap  <vm>                            List snapshots
  revertsnap <vm> <snapname>                Revert to a snapshot
  deletevm  <vm>                            Delete a VM disk (with confirmation)
  vminfo    <vm>                            Show disk info (format, size, snaps)
  listvms                                   List all VM disks
  ova_run   <path-to-ova>                   Import & boot an OVA file

  Defaults: RAM = 2048 MB, CPU = 2 cores
  VM storage: ${QEMU_VM_DIR:-~/VMs}
  Override storage dir with QEMU_VM_DIR env var.

Examples:
  newdisk testvm 15
  bootiso ubuntu-vm ubuntu-22.04.iso 20 4096 4
  runvm ubuntu-vm 4096 4
  rescuevm ubuntu-vm ubuntu.iso
  create_snap ubuntu-vm before-update
  listsnap ubuntu-vm
  revertsnap ubuntu-vm before-update
  deletevm old-vm
  vminfo ubuntu-vm
  listvms
  ova_run ~/Downloads/Parrot-security.ova

EOF
}

# ── Handle --install / --help flags ──────────────────────────────────

case "${1:-}" in
    --install) do_install; exit 0 ;;
    --help|-h) qemu_help; exit 0 ;;
esac

# ── Interactive CLI menu ─────────────────────────────────────────────

pause() { read -r -p "Press Enter to continue..."; }

while true; do
    clear
    printf '%b=====================================%b\n' "$BOLD" "$RESET"
    printf '%b        QEMU CLI VM TOOLKIT          %b\n' "$BOLD" "$RESET"
    printf '%b=====================================%b\n' "$BOLD" "$RESET"
    echo " 1) List VM disks"
    echo " 2) Create new disk"
    echo " 3) Boot VM from ISO"
    echo " 4) Boot installed VM"
    echo " 5) Rescue VM with ISO"
    echo " 6) Create snapshot"
    echo " 7) List snapshots"
    echo " 8) Revert snapshot"
    echo " 9) Delete VM"
    echo "10) VM disk info"
    echo "11) Import and boot OVA"
    echo "12) Help"
    echo " 0) Exit"
    echo "-------------------------------------"
    read -r -p "Select an option [0-12]: " choice

    case "$choice" in
        1)
            listvms
            pause
            ;;
        2)
            read -r -p "VM name: " m_vm
            read -r -p "Disk size (GB): " m_size
            newdisk "$m_vm" "$m_size"
            pause
            ;;
        3)
            read -r -p "VM name: " m_vm
            read -r -p "ISO path: " m_iso
            read -r -p "Disk size (GB): " m_size
            read -r -p "RAM (MB, default 2048): " m_ram
            read -r -p "CPU cores (default 2): " m_cpu
            bootiso "$m_vm" "$m_iso" "$m_size" "${m_ram:-2048}" "${m_cpu:-2}"
            pause
            ;;
        4)
            read -r -p "VM name: " m_vm
            read -r -p "RAM (MB, default 2048): " m_ram
            read -r -p "CPU cores (default 2): " m_cpu
            runvm "$m_vm" "${m_ram:-2048}" "${m_cpu:-2}"
            pause
            ;;
        5)
            read -r -p "VM name: " m_vm
            read -r -p "ISO path: " m_iso
            read -r -p "RAM (MB, default 2048): " m_ram
            read -r -p "CPU cores (default 2): " m_cpu
            rescuevm "$m_vm" "$m_iso" "${m_ram:-2048}" "${m_cpu:-2}"
            pause
            ;;
        6)
            read -r -p "VM name: " m_vm
            read -r -p "Snapshot name: " m_snap
            create_snap "$m_vm" "$m_snap"
            pause
            ;;
        7)
            read -r -p "VM name: " m_vm
            listsnap "$m_vm"
            pause
            ;;
        8)
            read -r -p "VM name: " m_vm
            read -r -p "Snapshot name: " m_snap
            revertsnap "$m_vm" "$m_snap"
            pause
            ;;
        9)
            read -r -p "VM name: " m_vm
            deletevm "$m_vm"
            pause
            ;;
        10)
            read -r -p "VM name: " m_vm
            vminfo "$m_vm"
            pause
            ;;
        11)
            read -r -p "OVA file path: " m_ova
            ova_run "$m_ova"
            pause
            ;;
        12)
            qemu_help
            pause
            ;;
        0)
            info "Exiting QEMU CLI Toolkit."
            break
            ;;
        *)
            err "Invalid option: $choice"
            pause
            ;;
    esac
done
