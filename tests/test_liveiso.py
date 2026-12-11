from qemu_cli_tool import liveiso, vmctl

GRUB = """
set timeout=5
set default=1
menuentry "SephOS Track A (live)" {
    set gfxpayload=keep
    linux /casper/vmlinuz boot=casper quiet splash ---
    initrd /casper/amd-ucode.img /casper/initrd
}
menuentry "SephOS Track A (live, boot self-test)" {
    linux /casper/vmlinuz boot=casper sephos.selftest=1 console=ttyS0 ---
    initrd /casper/initrd
}
"""


def test_picks_live_entry_not_selftest():
    entries = liveiso.parse_grub(GRUB)
    assert [e["title"] for e in entries] == [
        "SephOS Track A (live)", "SephOS Track A (live, boot self-test)"]
    live = liveiso.choose_live(entries)
    assert live["linux"] == "/casper/vmlinuz"
    assert live["initrd"] == "/casper/initrd"


def test_serial_args():
    assert liveiso.serial_args("boot=casper quiet splash --- console=tty1") == (
        "boot=casper systemd.default_device_timeout_sec=600 console=tty0 console=ttyS0,115200n8")


def test_kernel_boot_attaches_live_iso(env, monkeypatch):
    vms = env / "VMs"
    for f in ("sephos.iso", "k/vmlinuz", "k/initrd"):
        (vms / f).parent.mkdir(parents=True, exist_ok=True)
        (vms / f).write_text("x")
    path = env / "profiles.json"
    import json
    path.write_text(json.dumps({"profiles": [{
        "key": "sephos-track-a", "boot": "kernel", "iso": "sephos.iso",
        "kernel": "k/vmlinuz", "initrd": "k/initrd", "base_image": None,
        "append": "boot=casper console=ttyS0,115200n8", "cloud_init": False,
        "guest_ssh_port": None, "default_network": "user"}]}))
    monkeypatch.setenv("QEMU_CLI_PROFILES", str(path))
    inst = vmctl.create_instance("sephos-track-a", instance_id="live1",
                                 memory_mib=512, ttl_seconds=120)
    argv = json.load(open(inst.path + "/argv.json"))
    assert argv[argv.index("-kernel") + 1].endswith("k/vmlinuz")
    assert argv[argv.index("-initrd") + 1].endswith("k/initrd")
    assert argv[argv.index("-cdrom") + 1].endswith("sephos.iso")
    assert "console=ttyS0,115200n8" in argv[argv.index("-append") + 1]
    assert not any("disk.qcow2" in a for a in argv)  # live: no overlay disk


def test_live_user():
    assert liveiso.live_user("boot=casper username=sephos-live hostname=sephos") == "sephos-live"
    assert liveiso.live_user("boot=casper") is None


def test_alias_reuses_live_media_with_its_own_network(env, monkeypatch):
    import json
    vms = env / "VMs"
    for f in ("sephos.iso", "k/vmlinuz", "k/initrd"):
        (vms / f).parent.mkdir(parents=True, exist_ok=True)
        (vms / f).write_text("x")
    path = env / "profiles.json"
    path.write_text(json.dumps({"profiles": [{
        "key": "sephos-track-a", "boot": "kernel", "iso": "sephos.iso",
        "kernel": "k/vmlinuz", "initrd": "k/initrd", "base_image": None,
        "append": "boot=casper console=ttyS0,115200n8", "cloud_init": False,
        "guest_ssh_port": None, "default_network": "user"}]}))
    monkeypatch.setenv("QEMU_CLI_PROFILES", str(path))
    liveiso.alias("sephos-track-a", "tulpa-repro", "restricted", "Tulpa repro sandbox (SephOS, offline)")
    a, r = vmctl.get_profile("sephos-track-a"), vmctl.get_profile("tulpa-repro")
    assert r.boot == "kernel" and r.kernel == a.kernel and r.iso == a.iso and r.append == a.append
    assert r.default_network == "restricted" and not r.cloud_init and r.base_image is None
    assert r.label == "Tulpa repro sandbox (SephOS, offline)"
    inst = vmctl.create_instance("tulpa-repro", instance_id="rp1", memory_mib=512, ttl_seconds=120)
    assert inst.network == "restricted"
    argv = json.load(open(inst.path + "/argv.json"))
    assert argv[argv.index("-kernel") + 1].endswith("k/vmlinuz")
    assert any("restrict=on" in x for x in argv)
