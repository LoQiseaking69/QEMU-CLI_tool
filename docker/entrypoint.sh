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

# SephOS Track A live ISO from a URL you control (e.g. a GitHub release asset).
#   SEPHOS_TRACKA_ISO_URL     download URL, or space-separated part URLs (joined in order)
#   SEPHOS_TRACKA_ISO_SHA256  expected checksum (required: an unverified OS image is never installed)
#   SEPHOS_ISO_AUTH_TOKEN     optional bearer token (private GitHub release assets:
#                             use the API asset URL; the octet-stream header is sent)
fetch_sephos() {
  [ -n "${SEPHOS_TRACKA_ISO_URL:-}" ] || return 0
  if [ -z "${SEPHOS_TRACKA_ISO_SHA256:-}" ]; then
    echo "[entrypoint] SEPHOS_TRACKA_ISO_SHA256 not set; refusing to install an unverified image" >&2
    return 1
  fi
  # The file name carries the checksum, so pinning a new image re-downloads it.
  short=$(printf '%s' "$SEPHOS_TRACKA_ISO_SHA256" | cut -c1-12)
  iso="$QEMU_VM_DIR/sephos-track-a-$short.iso"
  if [ ! -s "$iso" ]; then
    tmp="$QEMU_VM_DIR/.download-sephos-track-a.iso"
    echo "[entrypoint] fetching SephOS Track A ISO"
    # One URL, or several space-separated part URLs joined in order (for hosts
    # with per-file size limits, e.g. a git branch holding 50 MB parts).
    : > "$tmp"
    for url in $SEPHOS_TRACKA_ISO_URL; do
      if [ -n "${SEPHOS_ISO_AUTH_TOKEN:-}" ]; then
        curl -fsSL --retry 3 -H "Authorization: Bearer $SEPHOS_ISO_AUTH_TOKEN" \
          -H "Accept: application/octet-stream" "$url" >> "$tmp"
      else
        curl -fsSL --retry 3 "$url" >> "$tmp"
      fi
    done
    got=$(sha256sum "$tmp" | awk '{print $1}')
    if [ "$got" != "$SEPHOS_TRACKA_ISO_SHA256" ]; then
      echo "[entrypoint] SephOS ISO checksum mismatch (got $got); not installing" >&2
      rm -f "$tmp"
      return 1
    fi
    mv "$tmp" "$iso"
  fi
  # Drop superseded images (the volume is small).
  for old in "$QEMU_VM_DIR"/sephos-track-a.iso "$QEMU_VM_DIR"/sephos-track-a-*.iso; do
    [ -e "$old" ] && [ "$old" != "$iso" ] && rm -f "$old"
  done
  python3 -m qemu_cli_tool.liveiso "$iso" sephos-track-a
}

fetch_sephos &

if [ "${QEMU_AGENT_FETCH_TULPA_BASE:-1}" != "0" ]; then
  fetch_tulpa_base &
fi

exec qemu-cli agent serve --host "${QEMU_AGENT_HOST}" --port "${QEMU_AGENT_PORT}"
