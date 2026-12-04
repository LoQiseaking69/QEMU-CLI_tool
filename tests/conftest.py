"""Test fixtures: fake qemu-img / qemu-system-* binaries and isolated dirs.

The fake qemu-system daemonizes like the real one (-daemonize + -pidfile),
serves a serial console that prints a banner and echoes input, and answers QMP
"quit" by exiting. That is enough to exercise create → attach → destroy.
"""

import os
import stat
import sys
import textwrap

import pytest

FAKE_QEMU = textwrap.dedent(
    r'''
    #!PYTHON
    import json, os, socket, sys, threading
    args = sys.argv[1:]
    def opt(name):
        return args[args.index(name) + 1] if name in args else None
    if os.environ.get("FAKE_QEMU_FAIL"):
        sys.stderr.write("qemu: could not open disk image\n"); sys.exit(1)
    pidfile = opt("-pidfile")
    con = [a for a in args if a.startswith("socket,id=con0,path=")][0]
    con_path = con.split("path=")[1].split(",")[0]
    qmp_path = opt("-qmp").split("unix:")[1].split(",")[0]
    with open(os.path.join(os.path.dirname(pidfile), "argv.json"), "w") as fh:
        json.dump(args, fh)
    if os.fork():
        sys.exit(0)
    os.setsid()
    if os.fork():
        os._exit(0)
    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)
    for p in (con_path, qmp_path):
        if os.path.exists(p): os.unlink(p)
    cs = socket.socket(socket.AF_UNIX); cs.bind(con_path); cs.listen(1)
    qs = socket.socket(socket.AF_UNIX); qs.bind(qmp_path); qs.listen(1)
    with open(pidfile, "w") as fh: fh.write(str(os.getpid()))
    def console():
        while True:
            c, _ = cs.accept()
            c.sendall(b"SephOS login: ")
            while True:
                d = c.recv(1024)
                if not d: break
                c.sendall(d)
    threading.Thread(target=console, daemon=True).start()
    while True:
        c, _ = qs.accept()
        f = c.makefile("rwb")
        f.write(b'{"QMP": {}}\n'); f.flush()
        for line in f:
            msg = json.loads(line)
            f.write(b'{"return": {}}\n'); f.flush()
            if msg.get("execute") == "quit":
                os._exit(0)
    '''
).replace("#!PYTHON", "#!" + sys.executable).lstrip()

FAKE_IMG = textwrap.dedent(
    r'''
    #!PYTHON
    import sys
    open(sys.argv[-2] if sys.argv[-1].endswith("G") else sys.argv[-1], "w").write("qcow2")
    '''
).replace("#!PYTHON", "#!" + sys.executable).lstrip()


def _exe(path, body):
    with open(path, "w") as fh:
        fh.write(body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)


@pytest.fixture
def env(tmp_path, monkeypatch):
    bins = tmp_path / "bin"
    bins.mkdir()
    for arch in ("x86_64", "arm", "aarch64"):
        _exe(bins / f"qemu-system-{arch}", FAKE_QEMU)
    _exe(bins / "qemu-img", FAKE_IMG)
    vms = tmp_path / "VMs"
    (vms / "sephos-zynq").mkdir(parents=True)
    for f in ("tulpa-dev.qcow2", "sephos-track-a.qcow2", "sephos-track-b.img",
              "sephos-zynq/uImage", "sephos-zynq/zynq-zed.dtb",
              "sephos-zynq/rootfs.img"):
        (vms / f).write_text("x")
    state = tmp_path / "state"
    monkeypatch.setenv("QEMU_VM_DIR", str(vms))
    monkeypatch.setenv("QEMU_CLI_STATE_DIR", str(state))
    monkeypatch.setenv("QEMU_CLI_SYSTEM_PREFIX", str(bins / "qemu-system-"))
    monkeypatch.setenv("QEMU_CLI_QEMU_IMG", str(bins / "qemu-img"))
    monkeypatch.delenv("QEMU_CLI_PROFILES", raising=False)
    yield tmp_path
    # Never leave fake daemons behind.
    from qemu_cli_tool import vmctl

    for inst in vmctl.list_instances():
        try:
            vmctl.destroy_instance(inst.id)
        except Exception:
            pass
