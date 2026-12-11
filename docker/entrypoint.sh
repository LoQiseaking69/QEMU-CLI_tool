#!/bin/sh
# Prepare the image volume, fetch missing base images in the background, run the agent.
set -eu

mkdir -p "$QEMU_VM_DIR" "$QEMU_CLI_STATE_DIR"

# Records of VMs that died with the previous container are cleared on start.
qemu-cli vm reap || true

# Fallback Tulpa dev / repro base when no SephOS image is configured: Ubuntu 24.04 minimal cloud image (cloud-init boots it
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

# SephOS images from URLs you control (e.g. a git branch of 50 MB parts, or a
# GitHub release asset). Both tracks are the Tulpa builds of SephOS:
#   SEPHOS_TRACKA_ISO_URL / _SHA256  Track A live ISO (Tulpa services, Linux LTS kernel)
#   SEPHOS_TRACKB_ISO_URL / _SHA256  Track B kernel ISO (the kernel written in Tulpa)
#   SEPHOS_ISO_AUTH_TOKEN            optional bearer token for private release assets
# A URL value may be several space-separated part URLs, joined in order. An image
# whose checksum doesn't match is never installed.
fetch_iso() {  # <track a|b> <url> <sha256>  → prints the installed path
  track=$1 urls=$2 want=$3
  if [ -z "$want" ]; then
    echo "[entrypoint] SEPHOS_TRACK$(echo "$track" | tr ab AB)_ISO_SHA256 not set; refusing to install an unverified image" >&2
    return 1
  fi
  # The file name carries the checksum, so pinning a new image re-downloads it.
  short=$(printf '%s' "$want" | cut -c1-12)
  iso="$QEMU_VM_DIR/sephos-track-$track-$short.iso"
  if [ ! -s "$iso" ]; then
    tmp="$QEMU_VM_DIR/.download-sephos-track-$track.iso"
    echo "[entrypoint] fetching SephOS Track $(echo "$track" | tr ab AB) ISO" >&2
    : > "$tmp"
    for url in $urls; do
      if [ -n "${SEPHOS_ISO_AUTH_TOKEN:-}" ]; then
        curl -fsSL --retry 3 -H "Authorization: Bearer $SEPHOS_ISO_AUTH_TOKEN" \
          -H "Accept: application/octet-stream" "$url" >> "$tmp" || { rm -f "$tmp"; return 1; }
      else
        curl -fsSL --retry 3 "$url" >> "$tmp" || { rm -f "$tmp"; return 1; }
      fi
    done
    got=$(sha256sum "$tmp" | awk '{print $1}')
    if [ "$got" != "$want" ]; then
      echo "[entrypoint] Track $track ISO checksum mismatch (got $got); not installing" >&2
      rm -f "$tmp"
      return 1
    fi
    mv "$tmp" "$iso"
  fi
  # Drop superseded images (the volume is small).
  for old in "$QEMU_VM_DIR"/sephos-track-$track-*.iso; do
    [ -e "$old" ] && [ "$old" != "$iso" ] && rm -f "$old"
  done
  printf '%s\n' "$iso"
}

fetch_sephos() {
  if [ -n "${SEPHOS_TRACKA_ISO_URL:-}" ]; then
    rm -f "$QEMU_VM_DIR/sephos-track-a.iso"   # pre-checksum-name leftover
    if iso=$(fetch_iso a "$SEPHOS_TRACKA_ISO_URL" "${SEPHOS_TRACKA_ISO_SHA256:-}"); then
      python3 -m qemu_cli_tool.liveiso "$iso" sephos-track-a
      # The Tulpa dev / repro boxes run the same Tulpa build of SephOS (Tulpa 3.6
      # toolchain, Tulpa services) instead of a stock Ubuntu cloud image.
      python3 -m qemu_cli_tool.liveiso --alias sephos-track-a tulpa-dev user \
        "Tulpa developer VM (SephOS)" \
        "SephOS Track A live with the Tulpa 3.6 toolchain, internet access. Log in as sephos-live (no password)."
      python3 -m qemu_cli_tool.liveiso --alias sephos-track-a tulpa-repro restricted \
        "Tulpa repro sandbox (SephOS, offline)" \
        "The same SephOS / Tulpa build with no outbound network, for reproducing a reported issue. Log in as sephos-live (no password)."
      rm -f "$QEMU_VM_DIR/tulpa-dev.qcow2"   # the old Ubuntu base is no longer used
    fi
  fi
  if [ -n "${SEPHOS_TRACKB_ISO_URL:-}" ]; then
    if iso=$(fetch_iso b "$SEPHOS_TRACKB_ISO_URL" "${SEPHOS_TRACKB_ISO_SHA256:-}"); then
      # the built-in sephos-track-b profile boots QEMU_VM_DIR/sephos-track-b.iso
      ln -sfn "$(basename "$iso")" "$QEMU_VM_DIR/sephos-track-b.iso"
      echo "[entrypoint] sephos-track-b: Tulpa kernel ISO $(basename "$iso")"
    fi
  fi
}

fetch_sephos &

# Without a SephOS image the Tulpa boxes fall back to the Ubuntu cloud image.
if [ -z "${SEPHOS_TRACKA_ISO_URL:-}" ] && [ "${QEMU_AGENT_FETCH_TULPA_BASE:-1}" != "0" ]; then
  fetch_tulpa_base &
fi

exec qemu-cli agent serve --host "${QEMU_AGENT_HOST}" --port "${QEMU_AGENT_PORT}"
