#!/bin/sh
# Prepare the image volume, fetch missing base images in the background, run the agent.
set -eu

mkdir -p "$QEMU_VM_DIR" "$QEMU_CLI_STATE_DIR"

# Records of VMs that died with the previous container are cleared on start.
qemu-cli vm reap || true

# Tulpa dev / repro base: Ubuntu 24.04 minimal cloud image (cloud-init boots it
# with the sandbox "dev" user and console autologin). Checksum-verified; set
# QEMU_AGENT_FETCH_TULPA_BASE=0 to manage the image yourself.
fetch_tulpa_base() {
  target="$QEMU_VM_DIR/tulpa-dev.qcow2"
  [ -s "$target" ] && return 0
  base="${TULPA_BASE_URL:-https://cloud-images.ubuntu.com/minimal/releases/noble/release}"
  file="${TULPA_BASE_FILE:-ubuntu-24.04-minimal-cloudimg-amd64.img}"
  tmp="$QEMU_VM_DIR/.download-$file"
  echo "[entrypoint] fetching $base/$file"
  curl -fsSL --retry 3 -o "$tmp" "$base/$file"
  want=$(curl -fsSL --retry 3 "$base/SHA256SUMS" | awk -v f="$file" '$2 == f || $2 == "*"f {print $1}')
  got=$(sha256sum "$tmp" | awk '{print $1}')
  if [ -z "$want" ] || [ "$want" != "$got" ]; then
    echo "[entrypoint] checksum mismatch for $file (want '$want', got '$got'); not installing" >&2
    rm -f "$tmp"
    return 1
  fi
  mv "$tmp" "$target"
  echo "[entrypoint] tulpa-dev base ready ($got)"
}

if [ "${QEMU_AGENT_FETCH_TULPA_BASE:-1}" != "0" ]; then
  fetch_tulpa_base &
fi

exec qemu-cli agent serve --host "${QEMU_AGENT_HOST}" --port "${QEMU_AGENT_PORT}"
