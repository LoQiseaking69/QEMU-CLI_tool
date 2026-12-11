import json
import os
import socket
import time

import pytest

from qemu_cli_tool import vmctl


def argv_of(inst):
    with open(os.path.join(inst.path, "argv.json")) as fh:
        return json.load(fh)


def test_builtin_profiles_present():
    keys = set(vmctl.BUILTIN_PROFILES)
    assert {"sephos-track-a", "sephos-track-b", "sephos-zynq",
            "tulpa-dev", "tulpa-repro"} <= keys


def test_profiles_report_missing_files(env):
    os.remove(env / "VMs" / "tulpa-dev.qcow2")
    profs = vmctl.load_profiles()
    assert profs["tulpa-dev"].missing_files()
    assert not profs["sephos-track-a"].missing_files()


def test_profiles_file_overrides_and_adds(env, monkeypatch):
    path = env / "profiles.json"
    path.write_text(json.dumps({"profiles": [
        {"key": "tulpa-dev", "overlay_size_gb": 64},
        {"key": "my-board", "label": "My board", "arch": "aarch64",
         "machine": "virt", "base_image": "tulpa-dev.qcow2"},
    ]}))
    monkeypatch.setenv("QEMU_CLI_PROFILES", str(path))
    profs = vmctl.load_profiles()
    assert profs["tulpa-dev"].overlay_size_gb == 64
    assert profs["tulpa-dev"].cloud_init is True  # inherited from built-in
    assert profs["my-board"].arch == "aarch64"


@pytest.mark.parametrize("bad", ["", "../etc", "a/b", ".hidden", "x" * 80, "a..b"])
def test_validate_id_rejects(bad):
    with pytest.raises(vmctl.VmError):
        vmctl.validate_id(bad)


def test_create_boots_overlay_and_destroys(env):
    inst = vmctl.create_instance("tulpa-repro", instance_id="t1", cpus=1,
                                 memory_mib=512, ttl_seconds=120,
                                 labels={"loqi.hermitech.io/engagement": "e1"})
    assert inst.alive()
    assert inst.status == "running"
    assert os.path.exists(os.path.join(inst.path, "disk.qcow2"))
    argv = argv_of(inst)
    netdev = argv[argv.index("-netdev") + 1]
    assert "restrict=on" in netdev  # repro sandboxes have no egress
    assert "hostfwd=tcp:127.0.0.1:" in netdev
    assert argv[argv.index("-m") + 1] == "512"

    # Console round-trip through the unix socket.
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(inst.console_socket)
        assert s.recv(64).startswith(b"SephOS login:")
        s.sendall(b"ping")
        assert s.recv(64) == b"ping"

    vmctl.destroy_instance("t1")
    assert not os.path.exists(inst.path)


def test_create_is_idempotent(env):
    a = vmctl.create_instance("tulpa-dev", instance_id="same", ttl_seconds=120)
    b = vmctl.create_instance("tulpa-dev", instance_id="same", ttl_seconds=120)
    assert a.pid == b.pid
    with pytest.raises(vmctl.VmError) as exc:
        vmctl.create_instance("sephos-track-a", instance_id="same")
    assert exc.value.status == 409


def test_zynq_profile_uses_arm_kernel_sd_and_gem(env):
    inst = vmctl.create_instance("sephos-zynq", instance_id="z1", cpus=1,
                                 memory_mib=512, ttl_seconds=120, network="user")
    argv = argv_of(inst)
    assert argv[argv.index("-machine") + 1] == "xilinx-zynq-a9"
    assert "-kernel" in argv and "-dtb" in argv
    assert any("if=sd" in a for a in argv)
    assert any("model=cadence_gem" in a for a in argv)


def test_track_b_has_no_network_and_debug_exit(env):
    inst = vmctl.create_instance("sephos-track-b", instance_id="b1", cpus=1,
                                 memory_mib=256, ttl_seconds=120)
    argv = argv_of(inst)
    assert argv[argv.index("-nic") + 1] == "none"
    assert "isa-debug-exit,iobase=0xf4,iosize=0x04" in argv
    assert inst.ssh_port is None
    # the Tulpa kernel boots from its GRUB ISO; there is no disk
    assert argv[argv.index("-cdrom") + 1].endswith("sephos-track-b.iso")
    assert not any(a.startswith("file=") and "disk.qcow2" in a for a in argv)


def test_missing_profile_files_refused(env):
    os.remove(env / "VMs" / "tulpa-dev.qcow2")
    with pytest.raises(vmctl.VmError) as exc:
        vmctl.create_instance("tulpa-dev")
    assert exc.value.status == 409


def test_qemu_failure_is_reported(env, monkeypatch):
    monkeypatch.setenv("FAKE_QEMU_FAIL", "1")
    with pytest.raises(vmctl.VmError) as exc:
        vmctl.create_instance("tulpa-dev", instance_id="f1")
    assert "could not open disk image" in str(exc.value)
    assert vmctl.load_instance("f1").status == "failed"


def test_bounds_enforced(env):
    with pytest.raises(vmctl.VmError):
        vmctl.create_instance("tulpa-dev", memory_mib=64)
    with pytest.raises(vmctl.VmError):
        vmctl.create_instance("tulpa-dev", network="bridge")


def test_reap_removes_expired(env):
    inst = vmctl.create_instance("tulpa-dev", instance_id="old", ttl_seconds=60)
    assert vmctl.reap(now=time.time() + 120) == ["old"]
    assert not inst.alive()


def test_default_user_data_autologins_dev_user():
    ud = vmctl.default_user_data("box1", ["ssh-ed25519 AAAA test"])
    assert ud.startswith("#cloud-config\n")
    assert "name: dev" in ud and "NOPASSWD:ALL" in ud
    assert "--autologin dev" in ud
    assert "ssh-ed25519 AAAA test" in ud
    import yaml  # noqa: F401  (optional: validate when PyYAML is present)
