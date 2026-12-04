"""Entry point for ``qemu-cli``.

* ``qemu-cli`` / ``qemu-cli --install`` / ``qemu-cli --help`` run the bundled
  interactive shell toolkit (qemu-set.sh), exactly as in 1.x.
* ``qemu-cli vm …``, ``qemu-cli profiles`` and ``qemu-cli agent …`` run the
  Python instance engine (disposable overlay VMs, JSON output, HTTP agent).
"""

from __future__ import annotations

import argparse
import json
import os
import select
import socket
import subprocess
import sys
from typing import List, Optional

from qemu_cli_tool import __version__, vmctl

PY_COMMANDS = {"vm", "profiles", "agent", "version"}


def _script_path() -> str:
    """Return the absolute path to the bundled qemu-set.sh."""
    return os.path.join(os.path.dirname(__file__), "qemu-set.sh")


def _run_shell(argv: List[str]) -> int:
    result = subprocess.run(
        ["bash", _script_path()] + argv,
        stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr,
    )
    return result.returncode


def _print(obj, as_json: bool) -> None:
    if as_json:
        print(json.dumps(obj, indent=2, default=str))
        return
    if isinstance(obj, list):
        for item in obj:
            _print(item, False)
            print()
        return
    for k, v in obj.items():
        print(f"{k:>16}: {v}")


def _console(instance_id: str) -> int:
    """Attach the local terminal to an instance's serial console (Ctrl-] quits)."""
    import termios
    import tty

    inst = vmctl.load_instance(instance_id)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.connect(inst.console_socket)
    print(f"Connected to {inst.id} ({inst.profile}). Press Ctrl-] to detach.\r")
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        while True:
            ready, _, _ = select.select([sock, fd], [], [])
            if sock in ready:
                data = sock.recv(4096)
                if not data:
                    break
                os.write(sys.stdout.fileno(), data)
            if fd in ready:
                data = os.read(fd, 1024)
                if b"\x1d" in data:
                    break
                sock.sendall(data)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        sock.close()
    print("\r\nDetached.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="qemu-cli")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("version", help="print the version")

    pp = sub.add_parser("profiles", help="list bootable instance profiles")
    pp.add_argument("--json", action="store_true")

    vm = sub.add_parser("vm", help="disposable overlay instances")
    vsub = vm.add_subparsers(dest="vm_command", required=True)

    c = vsub.add_parser("create", help="boot an instance from a profile")
    c.add_argument("profile")
    c.add_argument("--id")
    c.add_argument("--cpus", type=int, default=2)
    c.add_argument("--memory", type=int, default=2048, help="MiB")
    c.add_argument("--ttl", type=int, default=3600, help="seconds")
    c.add_argument("--network", choices=vmctl.NETWORK_MODES)
    c.add_argument("--ssh-key", action="append", default=[],
                   help="public key file to authorize (cloud-init profiles)")
    c.add_argument("--label", action="append", default=[], help="key=value")
    c.add_argument("--json", action="store_true")

    for name, helptext in (("status", "show one instance"),
                           ("destroy", "tear an instance down"),
                           ("console", "attach to the serial console")):
        sp = vsub.add_parser(name, help=helptext)
        sp.add_argument("id")
        if name != "console":
            sp.add_argument("--json", action="store_true")
    ls = vsub.add_parser("list", help="list instances")
    ls.add_argument("--json", action="store_true")
    vsub.add_parser("reap", help="destroy expired or dead instances")

    ag = sub.add_parser("agent", help="HTTP/WebSocket agent for LoQi")
    asub = ag.add_subparsers(dest="agent_command", required=True)
    s = asub.add_parser("serve", help="run the agent (needs QEMU_AGENT_TOKEN)")
    s.add_argument("--host", default=os.environ.get("QEMU_AGENT_HOST", "127.0.0.1"))
    s.add_argument("--port", type=int, default=int(os.environ.get("QEMU_AGENT_PORT", "8787")))
    s.add_argument("--tls-cert", default=os.environ.get("QEMU_AGENT_TLS_CERT"))
    s.add_argument("--tls-key", default=os.environ.get("QEMU_AGENT_TLS_KEY"))
    return p


def run_python(argv: List[str]) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "version":
            print(__version__)
        elif args.command == "profiles":
            data = [p.public() for p in vmctl.load_profiles().values()]
            if args.json:
                _print(data, True)
            else:
                for prof in data:
                    mark = "ready  " if prof["available"] else "missing"
                    print(f"[{mark}] {prof['key']:<16} {prof['label']}")
        elif args.command == "vm":
            if args.vm_command == "create":
                keys = []
                for path in args.ssh_key:
                    with open(os.path.expanduser(path)) as fh:
                        keys.append(fh.read().strip())
                labels = dict(kv.split("=", 1) for kv in args.label if "=" in kv)
                inst = vmctl.create_instance(
                    args.profile, instance_id=args.id, cpus=args.cpus,
                    memory_mib=args.memory, ttl_seconds=args.ttl,
                    network=args.network, labels=labels, ssh_keys=keys)
                _print(inst.public(), args.json)
            elif args.vm_command == "list":
                _print([i.public() for i in vmctl.list_instances()], args.json)
            elif args.vm_command == "status":
                _print(vmctl.load_instance(args.id).public(), args.json)
            elif args.vm_command == "destroy":
                _print(vmctl.destroy_instance(args.id).public(), args.json)
            elif args.vm_command == "console":
                return _console(args.id)
            elif args.vm_command == "reap":
                for rid in vmctl.reap():
                    print(f"reaped {rid}")
        elif args.command == "agent":
            from qemu_cli_tool import agent

            agent.serve(args.host, args.port, args.tls_cert, args.tls_key)
    except vmctl.VmError as exc:
        print(f"[✘] {exc}", file=sys.stderr)
        return 1
    return 0


def main(argv: Optional[List[str]] = None) -> None:
    """Dispatch to the Python engine or the interactive shell toolkit."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in PY_COMMANDS:
        sys.exit(run_python(argv))
    sys.exit(_run_shell(argv))
