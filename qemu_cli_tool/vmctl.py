"""Non-interactive VM engine for the QEMU CLI toolkit.

The interactive menu in ``qemu-set.sh`` manages long-lived, hand-built VMs.
This module manages *disposable instances*: each one boots from a read-only
base image through a private copy-on-write overlay, is reachable over a serial
console socket and a QMP control socket, and is reaped when its time-to-live
runs out. It is what ``qemu-cli vm …`` and the ``qemu-cli agent`` HTTP API
are built on, and what LoQi uses to spawn SephOS and Tulpa sandboxes.

Layout (all overridable with environment variables):

    QEMU_VM_DIR          ~/VMs                      base images (never written)
    QEMU_CLI_STATE_DIR   ~/.local/state/qemu-cli    instances/<id>/ live state
    QEMU_CLI_PROFILES    <state>/profiles.json      extra / overriding profiles

Binaries: ``QEMU_CLI_QEMU_IMG`` (default ``qemu-img``) and
``QEMU_CLI_SYSTEM_PREFIX`` (default ``qemu-system-``, the architecture is
appended).
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

# ── Paths and binaries ──────────────────────────────────────────────────────


def vm_dir() -> str:
    return os.path.expanduser(os.environ.get("QEMU_VM_DIR", "~/VMs"))


def state_dir() -> str:
    return os.path.expanduser(
        os.environ.get("QEMU_CLI_STATE_DIR", "~/.local/state/qemu-cli")
    )


def instances_dir() -> str:
    return os.path.join(state_dir(), "instances")


def qemu_img_bin() -> str:
    return os.environ.get("QEMU_CLI_QEMU_IMG", "qemu-img")


def qemu_system_bin(arch: str) -> str:
    return os.environ.get("QEMU_CLI_SYSTEM_PREFIX", "qemu-system-") + arch


class VmError(Exception):
    """A user-facing failure (bad input, missing image, QEMU refused to start)."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ── Validation (mirrors validate_name / validate_positive_int in the shell) ─

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_LABEL_RE = re.compile(r"^[A-Za-z0-9_./-]{1,128}$")


def validate_id(value: str, label: str = "Instance id") -> str:
    if not isinstance(value, str) or not _ID_RE.match(value) or ".." in value:
        raise VmError(
            f"{label} must be 1-64 chars of letters, digits, '.', '_' or '-' "
            "and must not start with a symbol."
        )
    return value


def bounded_int(value: Any, label: str, low: int, high: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise VmError(f"{label} must be an integer (got {value!r}).")
    if n < low or n > high:
        raise VmError(f"{label} must be between {low} and {high} (got {n}).")
    return n


# ── Profiles ────────────────────────────────────────────────────────────────


@dataclass
class Profile:
    """How to boot one kind of instance.

    ``base_image``, ``kernel``, ``dtb``, ``initrd`` and ``iso`` are resolved
    relative to QEMU_VM_DIR unless absolute. Only profiles (not raw paths) are
    selectable over the API, so the set of bootable files is whatever the
    operator configured.
    """

    key: str
    label: str
    arch: str = "x86_64"
    machine: str = "q35"
    boot: str = "disk"  # disk | iso | kernel
    base_image: Optional[str] = None
    base_format: str = "qcow2"
    disk_interface: str = "virtio"  # virtio | sd | ide | none
    overlay_size_gb: Optional[int] = None
    iso: Optional[str] = None
    kernel: Optional[str] = None
    initrd: Optional[str] = None
    dtb: Optional[str] = None
    append: Optional[str] = None
    cpu_model: Optional[str] = None
    firmware: Optional[str] = None  # e.g. OVMF.fd for UEFI
    nic_model: str = "virtio-net-pci"
    cloud_init: bool = False
    default_network: str = "restricted"  # none | restricted | user
    guest_ssh_port: Optional[int] = 22
    extra_args: List[str] = field(default_factory=list)
    description: str = ""
    tags: List[str] = field(default_factory=list)

    def resolve(self, path: Optional[str]) -> Optional[str]:
        if not path:
            return None
        path = os.path.expanduser(path)
        return path if os.path.isabs(path) else os.path.join(vm_dir(), path)

    def missing_files(self) -> List[str]:
        """Files the profile needs that are not on disk yet."""
        needed = [self.base_image, self.kernel, self.dtb, self.initrd]
        if self.boot == "iso" or (self.boot == "kernel" and self.iso):
            needed.append(self.iso)
        if self.firmware:
            needed.append(self.firmware)
        out = []
        for p in needed:
            resolved = self.resolve(p)
            if resolved and not os.path.exists(resolved):
                out.append(resolved)
        return out

    def public(self) -> Dict[str, Any]:
        d = asdict(self)
        d["available"] = not self.missing_files()
        d["missing"] = self.missing_files()
        return d


#: Built-in profiles for the HermiTech / Tulpa ecosystem. Drop the matching
#: images into QEMU_VM_DIR (or override paths in profiles.json).
BUILTIN_PROFILES: Dict[str, Profile] = {
    p.key: p
    for p in [
        Profile(
            key="sephos-track-a",
            label="SephOS · Track A (Tulpa on the Linux LTS kernel)",
            arch="x86_64",
            machine="q35",
            base_image="sephos-track-a.qcow2",
            overlay_size_gb=32,
            cloud_init=True,
            default_network="user",
            description="Deployable SephOS PC build: services written in Tulpa on "
            "the Linux LTS kernel, with Tulpa, .RAV IDE and the walking-raven boot. "
            "The entrypoint replaces this with a live-ISO profile when "
            "SEPHOS_TRACKA_ISO_URL is set.",
            tags=["sephos", "track-a", "tulpa", "desktop"],
        ),
        Profile(
            key="sephos-track-b",
            label="SephOS · Track B (Tulpa kernel)",
            arch="x86_64",
            machine="q35",
            boot="iso",
            iso="sephos-track-b.iso",
            disk_interface="none",
            guest_ssh_port=None,
            default_network="none",
            extra_args=[
                "-device",
                "isa-debug-exit,iobase=0xf4,iosize=0x04",
                "-no-reboot",
            ],
            description="Freestanding x86-64 kernel written in Tulpa (no C runtime), "
            "booted by GRUB via Multiboot2. Serial console only: it prints its "
            "early-init report and SEPHOS-TRACKB-BOOT-OK, then halts.",
            tags=["sephos", "track-b", "tulpa", "kernel"],
        ),
        Profile(
            key="sephos-zynq",
            label="SephOS · Zynq-7000 embedded (ZedBoard emulation)",
            arch="arm",
            machine="xilinx-zynq-a9",
            boot="kernel",
            kernel="sephos-zynq/uImage",
            dtb="sephos-zynq/zynq-zed.dtb",
            base_image="sephos-zynq/rootfs.img",
            base_format="raw",
            disk_interface="sd",
            append="console=ttyPS0,115200 root=/dev/mmcblk0 rw earlyprintk",
            nic_model="cadence_gem",
            guest_ssh_port=22,
            description="Embedded SephOS on an emulated Zynq-7000 (Cortex-A9). "
            "Try the ZedBoard flow before buying the board.",
            tags=["sephos", "embedded", "fpga", "zynq", "arm"],
        ),
        Profile(
            key="tulpa-dev",
            label="Tulpa developer VM (SephOS)",
            arch="x86_64",
            machine="q35",
            base_image="tulpa-dev.qcow2",
            overlay_size_gb=24,
            cloud_init=True,
            default_network="user",
            description="SephOS Track A with the Tulpa 3.6 toolchain for building "
            "and testing Tulpa packages, with internet access. The entrypoint "
            "points this at the SephOS live ISO when SEPHOS_TRACKA_ISO_URL is set.",
            tags=["tulpa", "dev", "sephos"],
        ),
        Profile(
            key="tulpa-repro",
            label="Tulpa repro sandbox (SephOS, offline)",
            arch="x86_64",
            machine="q35",
            base_image="tulpa-dev.qcow2",
            overlay_size_gb=16,
            cloud_init=True,
            default_network="restricted",
            description="The same SephOS / Tulpa build with no outbound network: "
            "reproduce a reported issue against a clean, known build.",
            tags=["tulpa", "repro", "support", "sephos"],
        ),
    ]
}


def profiles_file() -> str:
    return os.path.expanduser(
        os.environ.get(
            "QEMU_CLI_PROFILES", os.path.join(state_dir(), "profiles.json")
        )
    )


def load_profiles() -> Dict[str, Profile]:
    """Built-ins, then entries from profiles.json (which may override them)."""
    profiles = dict(BUILTIN_PROFILES)
    path = profiles_file()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError) as exc:
            raise VmError(f"Could not read profiles file {path}: {exc}", 500)
        entries = raw.get("profiles", raw) if isinstance(raw, dict) else raw
        if isinstance(entries, dict):
            entries = [dict(v, key=k) for k, v in entries.items()]
        known = set(Profile.__dataclass_fields__)  # type: ignore[attr-defined]
        for entry in entries or []:
            key = validate_id(str(entry.get("key", "")), "Profile key")
            base = asdict(profiles[key]) if key in profiles else {}
            base.update({k: v for k, v in entry.items() if k in known})
            base.setdefault("label", key)
            profiles[key] = Profile(**base)
    return profiles


def get_profile(key: str) -> Profile:
    profiles = load_profiles()
    if key not in profiles:
        raise VmError(f"Unknown profile '{key}'.", 404)
    return profiles[key]


# ── Host capabilities ──────────────────────────────────────────────────────

_HOST_ARCH = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64",
              "arm64": "aarch64"}


def host_arch() -> str:
    return _HOST_ARCH.get(platform.machine().lower(), platform.machine().lower())


def kvm_available() -> bool:
    return os.access("/dev/kvm", os.R_OK | os.W_OK)


def accel_args(arch: str) -> List[str]:
    if kvm_available() and arch == host_arch():
        return ["-accel", "kvm", "-cpu", "host"]
    return ["-accel", "tcg"]


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ── Instance records ────────────────────────────────────────────────────────

NETWORK_MODES = ("none", "restricted", "user")


@dataclass
class Instance:
    id: str
    profile: str
    arch: str
    cpus: int
    memory_mib: int
    network: str
    created_at: float
    expires_at: float
    pid: Optional[int] = None
    ssh_port: Optional[int] = None
    accel: str = "tcg"
    labels: Dict[str, str] = field(default_factory=dict)
    status: str = "provisioning"
    message: Optional[str] = None

    @property
    def path(self) -> str:
        return os.path.join(instances_dir(), self.id)

    @property
    def console_socket(self) -> str:
        return os.path.join(self.path, "console.sock")

    @property
    def console_log(self) -> str:
        """Everything the guest wrote to its serial port (QEMU's chardev log)."""
        return os.path.join(self.path, "console.log")

    @property
    def qmp_socket(self) -> str:
        return os.path.join(self.path, "qmp.sock")

    def public(self) -> Dict[str, Any]:
        d = asdict(self)
        d["running"] = self.alive()
        d["status"] = "running" if d["running"] else self.status
        d["ttl_remaining"] = max(0, int(self.expires_at - time.time()))
        return d

    def alive(self) -> bool:
        if not self.pid:
            return False
        try:
            os.kill(self.pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        # A zombie child still answers kill(0); treat it as gone.
        try:
            with open(f"/proc/{self.pid}/stat", "r") as fh:
                return fh.read().split(")")[-1].split()[0] != "Z"
        except OSError:
            return True

    def save(self) -> None:
        tmp = os.path.join(self.path, "meta.json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(asdict(self), fh, indent=2)
        os.replace(tmp, os.path.join(self.path, "meta.json"))


def load_instance(instance_id: str) -> Instance:
    validate_id(instance_id)
    meta = os.path.join(instances_dir(), instance_id, "meta.json")
    if not os.path.exists(meta):
        raise VmError(f"Instance '{instance_id}' not found.", 404)
    with open(meta, "r", encoding="utf-8") as fh:
        return Instance(**json.load(fh))


def list_instances() -> List[Instance]:
    root = instances_dir()
    if not os.path.isdir(root):
        return []
    out = []
    for name in sorted(os.listdir(root)):
        try:
            out.append(load_instance(name))
        except (VmError, ValueError, TypeError, OSError):
            continue
    return out


# ── QEMU command construction ──────────────────────────────────────────────


#: Serial-console autologin for the sandbox user. Sandboxes are disposable and
#: reached only through LoQi's authenticated, audited terminal, so the console
#: lands straight in a shell instead of a login prompt nobody has a password for.
AUTOLOGIN_DROPIN = (
    "[Service]\n"
    "ExecStart=\n"
    "ExecStart=-/sbin/agetty --autologin dev --keep-baud 115200,57600,38400,9600 %I $TERM\n"
)


def default_user_data(instance_id: str, ssh_keys: List[str]) -> str:
    """cloud-config: a passwordless-sudo "dev" user, console autologin, no SSH passwords."""
    lines = [
        "#cloud-config",
        f"hostname: {instance_id[:63]}",
        "ssh_pwauth: false",
        "users:",
        "  - name: dev",
        "    gecos: Sandbox user",
        "    shell: /bin/bash",
        "    sudo: ALL=(ALL) NOPASSWD:ALL",
        "    lock_passwd: true",
    ]
    if ssh_keys:
        lines.append("    ssh_authorized_keys:")
        lines += [f"      - {json.dumps(k)}" for k in ssh_keys]
    lines += [
        "write_files:",
        "  - path: /etc/systemd/system/serial-getty@ttyS0.service.d/autologin.conf",
        "    content: " + json.dumps(AUTOLOGIN_DROPIN),
        "runcmd:",
        "  - [systemctl, daemon-reload]",
        "  - [systemctl, restart, serial-getty@ttyS0.service]",
    ]
    return "\n".join(lines) + "\n"


def _cloud_init_seed(inst_path: str, instance_id: str,
                     ssh_keys: List[str], user_data: Optional[str]) -> Optional[str]:
    """Build a NoCloud seed ISO; returns None when no ISO tool is installed."""
    seed_dir = os.path.join(inst_path, "seed")
    os.makedirs(seed_dir, exist_ok=True)
    if user_data is None:
        user_data = default_user_data(instance_id, ssh_keys)
    with open(os.path.join(seed_dir, "user-data"), "w") as fh:
        fh.write(user_data)
    with open(os.path.join(seed_dir, "meta-data"), "w") as fh:
        fh.write(f"instance-id: {instance_id}\nlocal-hostname: {instance_id[:63]}\n")
    iso = os.path.join(inst_path, "seed.iso")
    files = [os.path.join(seed_dir, "user-data"), os.path.join(seed_dir, "meta-data")]
    if shutil.which("cloud-localds"):
        cmd = ["cloud-localds", iso] + files
    else:
        tool = next((t for t in ("genisoimage", "mkisofs", "xorrisofs")
                     if shutil.which(t)), None)
        if not tool:
            return None
        cmd = [tool, "-output", iso, "-volid", "cidata", "-joliet", "-rock"] + files
    subprocess.run(cmd, check=True, capture_output=True)
    return iso


def build_command(profile: Profile, inst: Instance,
                  overlay: Optional[str], seed_iso: Optional[str]) -> List[str]:
    cmd = [qemu_system_bin(profile.arch), "-name", f"loqi-{inst.id}",
           "-machine", profile.machine, "-smp", str(inst.cpus),
           "-m", str(inst.memory_mib), "-display", "none",
           "-monitor", "none",
           # logfile keeps what the guest printed before anyone attached (a
           # kernel that prints its boot report and halts, early boot messages)
           "-chardev", f"socket,id=con0,path={inst.console_socket},server=on,wait=off,"
                       f"logfile={inst.console_log},logappend=on",
           "-serial", "chardev:con0",
           "-qmp", f"unix:{inst.qmp_socket},server=on,wait=off",
           "-pidfile", os.path.join(inst.path, "qemu.pid"),
           "-daemonize"]
    accel = accel_args(profile.arch)
    if profile.cpu_model and "-cpu" not in accel:
        accel += ["-cpu", profile.cpu_model]
    cmd += accel
    if profile.firmware:
        cmd += ["-bios", profile.resolve(profile.firmware) or ""]

    if overlay:
        if profile.disk_interface == "sd":
            cmd += ["-drive", f"file={overlay},format=qcow2,if=sd"]
        elif profile.disk_interface == "ide":
            cmd += ["-drive", f"file={overlay},format=qcow2,if=ide"]
        elif profile.disk_interface != "none":
            cmd += ["-drive", f"file={overlay},format=qcow2,if=virtio"]

    if profile.boot == "iso":
        cmd += ["-cdrom", profile.resolve(profile.iso) or "", "-boot", "d"]
    elif profile.boot == "kernel":
        cmd += ["-kernel", profile.resolve(profile.kernel) or ""]
        if profile.dtb:
            cmd += ["-dtb", profile.resolve(profile.dtb) or ""]
        if profile.initrd:
            cmd += ["-initrd", profile.resolve(profile.initrd) or ""]
        if profile.append:
            cmd += ["-append", profile.append]
        if profile.iso:
            # Live media: kernel booted directly, root filesystem from the ISO.
            cmd += ["-cdrom", profile.resolve(profile.iso) or ""]

    if seed_iso:
        cmd += ["-drive", f"file={seed_iso},format=raw,if=virtio,readonly=on"]

    if inst.network == "none":
        cmd += ["-nic", "none"]
    else:
        opts = "user,id=n0"
        if inst.network == "restricted":
            opts += ",restrict=on"
        if inst.ssh_port and profile.guest_ssh_port:
            opts += f",hostfwd=tcp:127.0.0.1:{inst.ssh_port}-:{profile.guest_ssh_port}"
        if profile.nic_model == "cadence_gem":
            cmd += ["-nic", opts.replace("user,id=n0", "user") + ",model=cadence_gem"]
        else:
            cmd += ["-netdev", opts, "-device", f"{profile.nic_model},netdev=n0"]

    cmd += list(profile.extra_args)
    return cmd


# ── Lifecycle ───────────────────────────────────────────────────────────────


def create_instance(profile_key: str, *, instance_id: Optional[str] = None,
                    cpus: int = 2, memory_mib: int = 2048,
                    ttl_seconds: int = 3600, network: Optional[str] = None,
                    labels: Optional[Dict[str, str]] = None,
                    ssh_keys: Optional[List[str]] = None,
                    user_data: Optional[str] = None) -> Instance:
    """Boot a disposable instance. Idempotent on ``instance_id``."""
    profile = get_profile(profile_key)
    instance_id = validate_id(instance_id or uuid.uuid4().hex[:12])
    try:
        existing = load_instance(instance_id)
        if existing.profile != profile_key:
            raise VmError(f"Instance '{instance_id}' exists with another profile.", 409)
        return existing
    except VmError as exc:
        if exc.status != 404:
            raise

    cpus = bounded_int(cpus, "CPU count", 1, max(1, os.cpu_count() or 1))
    memory_mib = bounded_int(memory_mib, "Memory (MiB)", 128, 262144)
    ttl_seconds = bounded_int(ttl_seconds, "TTL (seconds)", 60, 7 * 86400)
    network = network or profile.default_network
    if network not in NETWORK_MODES:
        raise VmError(f"Network must be one of {', '.join(NETWORK_MODES)}.")
    clean_labels = {}
    for k, v in (labels or {}).items():
        if not _LABEL_RE.match(str(k)) or len(str(v)) > 256:
            raise VmError(f"Invalid label {k!r}.")
        clean_labels[str(k)] = str(v)

    missing = profile.missing_files()
    if missing:
        raise VmError(
            f"Profile '{profile.key}' is not installed on this host; missing: "
            + ", ".join(missing), 409)

    now = time.time()
    inst = Instance(
        id=instance_id, profile=profile.key, arch=profile.arch, cpus=cpus,
        memory_mib=memory_mib, network=network, created_at=now,
        expires_at=now + ttl_seconds, labels=clean_labels,
        accel="kvm" if "kvm" in accel_args(profile.arch) else "tcg",
    )
    if network != "none" and profile.guest_ssh_port:
        inst.ssh_port = free_port()

    os.makedirs(instances_dir(), exist_ok=True)
    os.makedirs(inst.path, mode=0o700)
    inst.save()
    try:
        overlay = None
        base = profile.resolve(profile.base_image)
        if base:
            overlay = os.path.join(inst.path, "disk.qcow2")
            img_cmd = [qemu_img_bin(), "create", "-q", "-f", "qcow2",
                       "-F", profile.base_format, "-b", base, overlay]
            if profile.overlay_size_gb:
                img_cmd.append(f"{profile.overlay_size_gb}G")
            _run(img_cmd, "Could not create the overlay disk")

        seed = None
        if profile.cloud_init:
            try:
                seed = _cloud_init_seed(inst.path, inst.id, ssh_keys or [], user_data)
            except subprocess.CalledProcessError as exc:
                raise VmError(f"cloud-init seed failed: {exc.stderr!r}", 500)

        cmd = build_command(profile, inst, overlay, seed)
        with open(os.path.join(inst.path, "cmdline.json"), "w") as fh:
            json.dump(cmd, fh)
        _run(cmd, "QEMU refused to start", log=os.path.join(inst.path, "qemu.log"))
        inst.pid = _read_pid(os.path.join(inst.path, "qemu.pid"))
        inst.status = "running" if inst.alive() else "failed"
        if inst.status == "failed":
            inst.message = "QEMU exited right after start; see qemu.log."
        inst.save()
        return inst
    except Exception as exc:
        inst.status = "failed"
        inst.message = str(exc)
        inst.save()
        raise


def _run(cmd: List[str], what: str, log: Optional[str] = None) -> None:
    """Run a short-lived command. With ``log``, output goes to that file
    instead of a pipe: a daemonizing QEMU can keep inherited pipe ends open,
    which would make a pipe read block until the VM exits."""
    try:
        if log:
            with open(log, "ab") as fh:
                res = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=fh,
                                     stderr=subprocess.STDOUT, timeout=120)
            with open(log, "r", encoding="utf-8", errors="replace") as fh:
                output = fh.read()[-2000:]
        else:
            res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                                 text=True, timeout=120)
            output = res.stderr or res.stdout
    except FileNotFoundError:
        raise VmError(f"{what}: '{cmd[0]}' is not installed (run qemu-cli --install).", 500)
    except subprocess.TimeoutExpired:
        raise VmError(f"{what}: timed out.", 500)
    if res.returncode != 0:
        raise VmError(f"{what}: {output.strip()[-500:]}", 500)


def _read_pid(path: str) -> Optional[int]:
    for _ in range(50):
        try:
            with open(path, "r") as fh:
                return int(fh.read().strip())
        except (OSError, ValueError):
            time.sleep(0.05)
    return None


def qmp(inst: Instance, command: str, args: Optional[dict] = None,
        timeout: float = 3.0) -> Any:
    """Send one QMP command and return its ``return`` value."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(inst.qmp_socket)
        f = s.makefile("rwb")
        f.readline()  # greeting
        f.write(b'{"execute":"qmp_capabilities"}\n')
        f.flush()
        f.readline()
        msg = {"execute": command}
        if args:
            msg["arguments"] = args
        f.write(json.dumps(msg).encode() + b"\n")
        f.flush()
        while True:
            line = f.readline()
            if not line:
                raise VmError("QMP closed the connection.", 500)
            reply = json.loads(line)
            if "return" in reply:
                return reply["return"]
            if "error" in reply:
                raise VmError(f"QMP error: {reply['error'].get('desc')}", 500)


def destroy_instance(instance_id: str, keep_files: bool = False) -> Instance:
    """Stop QEMU (QMP quit, then SIGTERM, then SIGKILL) and remove state."""
    inst = load_instance(instance_id)
    if inst.alive():
        try:
            qmp(inst, "quit")
        except (OSError, VmError, ValueError):
            pass
        _wait_dead(inst, 3.0)
    if inst.alive() and inst.pid:
        try:
            os.kill(inst.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        _wait_dead(inst, 3.0)
    if inst.alive() and inst.pid:
        try:
            os.kill(inst.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        _wait_dead(inst, 2.0)
    inst.status = "terminated"
    if keep_files:
        inst.save()
    else:
        shutil.rmtree(inst.path, ignore_errors=True)
    return inst


def _wait_dead(inst: Instance, seconds: float) -> None:
    deadline = time.time() + seconds
    while inst.alive() and time.time() < deadline:
        try:
            if inst.pid:
                os.waitpid(inst.pid, os.WNOHANG)
        except ChildProcessError:
            pass
        time.sleep(0.1)


def reap(now: Optional[float] = None) -> List[str]:
    """Destroy expired instances and clear records of dead ones."""
    now = now or time.time()
    reaped = []
    for inst in list_instances():
        if inst.expires_at <= now or (inst.status == "running" and not inst.alive()):
            try:
                destroy_instance(inst.id)
                reaped.append(inst.id)
            except VmError:
                continue
    return reaped


def host_summary() -> Dict[str, Any]:
    insts = [i for i in list_instances() if i.alive()]
    return {
        "host_arch": host_arch(),
        "kvm": kvm_available(),
        "cpus": os.cpu_count(),
        "vm_dir": vm_dir(),
        "state_dir": state_dir(),
        "live_instances": len(insts),
        "allocated_memory_mib": sum(i.memory_mib for i in insts),
        "allocated_cpus": sum(i.cpus for i in insts),
    }



def console_backlog(inst: Instance, limit: int = 64 * 1024) -> bytes:
    """The last ``limit`` bytes the guest printed, for a console that just attached."""
    try:
        with open(inst.console_log, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - limit))
            return fh.read()
    except OSError:
        return b""
