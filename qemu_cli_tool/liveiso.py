"""Turn a live ISO (casper-style, e.g. SephOS Track A) into a bootable profile.

The ISO's GRUB menu waits on a keypress and its default entry may be a
self-test that powers off, which is no use behind a web terminal. Instead we
read boot/grub/grub.cfg, pick the plain live entry, extract its kernel and
initrd, and boot them directly with a serial console, keeping the ISO as the
live root filesystem.

    python3 -m qemu_cli_tool.liveiso /data/vms/sephos-tracka.iso sephos-track-a
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from typing import Dict, List, Optional, Tuple

from qemu_cli_tool import vmctl

SKIP_TITLE = re.compile(r"self[- ]?test|safe|nomodeset|memtest|install|check", re.I)
DROP_ARGS = {"quiet", "splash", "---", "--"}


def parse_grub(cfg: str) -> List[Dict[str, str]]:
    """menuentry blocks → [{title, linux, args, initrd}] (top level and submenus)."""
    entries: List[Dict[str, str]] = []
    for m in re.finditer(r"menuentry\s+(['\"])(.*?)\1[^{]*\{(.*?)\n\s*\}", cfg, re.S):
        title, body = m.group(2), m.group(3)
        linux = re.search(r"^\s*linux(?:efi|16)?\s+(\S+)(.*)$", body, re.M)
        initrd = re.search(r"^\s*initrd(?:efi|16)?\s+(.+)$", body, re.M)
        if not linux:
            continue
        entries.append({
            "title": title,
            "linux": linux.group(1),
            "args": linux.group(2).strip(),
            # Several initrds may be listed; QEMU takes one, so use the last
            # (casper puts microcode first, the real initrd last).
            "initrd": initrd.group(1).split()[-1] if initrd else "",
        })
    return entries


def choose_live(entries: List[Dict[str, str]]) -> Optional[Dict[str, str]]:
    for e in entries:
        if not SKIP_TITLE.search(e["title"]):
            return e
    return entries[0] if entries else None


def live_user(args: str) -> Optional[str]:
    """casper's username= is the passwordless live-session account."""
    m = re.search(r"(?:^|\s)username=(\S+)", args)
    return m.group(1) if m else None


# Under software emulation (TCG, e.g. on Railway) udev can take longer than systemd's
# default 90 s to announce ttyS0; serial-getty then fails its dependency and the web
# terminal never gets a login prompt. Give devices ten minutes.
SLOW_HOST_ARGS = ["systemd.default_device_timeout_sec=600"]


def serial_args(args: str) -> str:
    """Drop quiet/splash, route the console to the serial port, tolerate slow hosts."""
    kept = [a for a in shlex.split(args)
            if a not in DROP_ARGS and not a.startswith("console=")
            and not a.startswith("systemd.default_device_timeout_sec=")]
    return " ".join(kept + SLOW_HOST_ARGS + ["console=tty0", "console=ttyS0,115200n8"])


def _bsdtar_extract(iso: str, members: List[str], dest: str) -> None:
    os.makedirs(dest, exist_ok=True)
    subprocess.run(["bsdtar", "-xf", iso, "-C", dest] + [m.lstrip("/") for m in members],
                   check=True, capture_output=True)


def install(iso: str, key: str = "sephos-track-a") -> Tuple[str, Dict[str, object]]:
    """Extract kernel/initrd next to the ISO and write the profile override."""
    work = os.path.join(os.path.dirname(iso), key)
    _bsdtar_extract(iso, ["boot/grub/grub.cfg"], work)
    with open(os.path.join(work, "boot", "grub", "grub.cfg"), "r", errors="replace") as fh:
        entry = choose_live(parse_grub(fh.read()))
    if not entry or not entry["initrd"]:
        raise vmctl.VmError(f"No bootable live entry found in {iso}'s grub.cfg", 500)
    _bsdtar_extract(iso, [entry["linux"], entry["initrd"]], work)
    override: Dict[str, object] = {
        "key": key,
        "boot": "kernel",
        "machine": "q35",
        "iso": iso,
        "kernel": os.path.join(work, entry["linux"].lstrip("/")),
        "initrd": os.path.join(work, entry["initrd"].lstrip("/")),
        "append": serial_args(entry["args"]),
        "base_image": None,
        "cloud_init": False,
        "guest_ssh_port": None,
        "default_network": "user",
        "description": (
            f"Live boot of {os.path.basename(iso)} ({entry['title']}), serial console."
            + (f" Log in as {user} (no password)." if (user := live_user(entry["args"])) else "")
        ),
    }
    path = vmctl.profiles_file()
    data: Dict[str, object] = {"profiles": []}
    if os.path.exists(path):
        with open(path) as fh:
            data = json.load(fh)
    profiles = [p for p in data.get("profiles", []) if p.get("key") != key]  # type: ignore[union-attr]
    profiles.append(override)
    data["profiles"] = profiles
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        json.dump(data, fh, indent=2)
    return entry["title"], override


def alias(src_key: str, key: str, network: str, label: Optional[str] = None,
          description: Optional[str] = None) -> Dict[str, object]:
    """Add profile ``key`` booting the same live media as ``src_key`` (same kernel,
    initrd and ISO, nothing extracted twice) with its own network posture."""
    if network not in vmctl.NETWORK_MODES:
        raise vmctl.VmError(f"Network must be one of {', '.join(vmctl.NETWORK_MODES)}.")
    path = vmctl.profiles_file()
    with open(path) as fh:
        data = json.load(fh)
    profiles = [p for p in data.get("profiles", []) if p.get("key") != key]
    src = next((p for p in profiles if p.get("key") == src_key), None)
    if not src:
        raise vmctl.VmError(f"Profile '{src_key}' is not installed from a live ISO yet", 409)
    entry = dict(src, key=key, default_network=network)
    if label:
        entry["label"] = label
    if description:
        entry["description"] = description
    profiles.append(entry)
    data["profiles"] = profiles
    with open(path, "w") as fh:
        json.dump(data, fh, indent=2)
    return entry


if __name__ == "__main__":  # pragma: no cover - thin CLI
    if sys.argv[1] == "--alias":
        # --alias SRC KEY NETWORK [LABEL] [DESCRIPTION]
        a = sys.argv[2:]
        e = alias(a[0], a[1], a[2], a[3] if len(a) > 3 else None, a[4] if len(a) > 4 else None)
        print(f"[liveiso] {e['key']}: same live media as {a[0]}, network {e['default_network']}")
    else:
        iso_path = sys.argv[1]
        profile_key = sys.argv[2] if len(sys.argv) > 2 else "sephos-track-a"
        title, prof = install(iso_path, profile_key)
        print(f"[liveiso] {profile_key}: booting '{title}' with: {prof['append']}")
