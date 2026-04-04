#!/usr/bin/env bash
# install-qemu-cli.sh
# Standalone, moveable installer for the QEMU CLI VM Toolkit.
#
# Run this script from any directory:
#   chmod +x install-qemu-cli.sh
#   ./install-qemu-cli.sh
#
# What it does:
#   1. Clones the QEMU-CLI_tool repository into a temporary directory.
#   2. Installs it as a local pip package (provides the "qemu-cli" command).
#   3. Cleans up the temporary clone.
#
# After installation, run:
#   qemu-cli            # interactive menu
#   qemu-cli --help     # show help
#   qemu-cli --install  # install QEMU/KVM system dependencies

set -euo pipefail

# ── Colour helpers (disabled when stdout is not a terminal) ──────────
if [[ -t 1 ]]; then
    RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
    CYAN='\033[0;36m'; BOLD='\033[1m'; RESET='\033[0m'
else
    RED=''; GREEN=''; YELLOW=''; CYAN=''; BOLD=''; RESET=''
fi

info()  { printf '%b[*]%b %s\n' "$CYAN"   "$RESET" "$*"; }
ok()    { printf '%b[✔]%b %s\n' "$GREEN"  "$RESET" "$*"; }
warn()  { printf '%b[!]%b %s\n' "$YELLOW" "$RESET" "$*" >&2; }
err()   { printf '%b[✘]%b %s\n' "$RED"    "$RESET" "$*" >&2; }

REPO_URL="https://github.com/LoQiseaking69/QEMU-CLI_tool.git"

# ── Pre-flight checks ───────────────────────────────────────────────
for cmd in git python3 pip; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        # pip is sometimes accessible only via python3 -m pip
        if [[ "$cmd" == "pip" ]] && python3 -m pip --version >/dev/null 2>&1; then
            continue
        fi
        err "Required command not found: $cmd"
        err "Please install $cmd and re-run this script."
        exit 1
    fi
done

# ── Clone into a temporary directory ─────────────────────────────────
TMPDIR_CLONE="$(mktemp -d)"
cleanup() { rm -rf -- "$TMPDIR_CLONE"; }
trap cleanup EXIT

info "Cloning QEMU-CLI_tool into temporary directory..."
git clone --depth 1 "$REPO_URL" "$TMPDIR_CLONE/QEMU-CLI_tool"

# ── Install via pip ──────────────────────────────────────────────────
info "Installing qemu-cli-tool as a pip package..."
python3 -m pip install "$TMPDIR_CLONE/QEMU-CLI_tool" --quiet

ok "Installation complete!"
echo ""
printf '%b── Getting started ──────────────────────────────────%b\n' "$BOLD" "$RESET"
echo "  qemu-cli            Launch the interactive VM toolkit"
echo "  qemu-cli --help     Show available commands"
echo "  qemu-cli --install  Install QEMU/KVM system packages"
echo ""
info "If 'qemu-cli' is not found, ensure your pip scripts directory is in \$PATH."
