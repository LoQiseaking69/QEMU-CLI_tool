import pytest

from qemu_cli_tool import agent, vmctl

TOKEN = "t" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
async def client(env, aiohttp_client):
    limits = agent.Limits()
    limits.max_instances = 2
    limits.max_memory_mib = 1024
    app = agent.make_app(TOKEN, limits, reap_interval=0)
    return await aiohttp_client(app)


def test_refuses_short_token():
    with pytest.raises(SystemExit):
        agent.make_app("short")


async def test_health_is_public_and_hides_paths(client):
    r = await client.get("/v1/health")
    body = await r.json()
    assert r.status == 200 and body["ok"]
    assert "vm_dir" not in body and "state_dir" not in body


async def test_auth_required(client):
    assert (await client.get("/v1/profiles")).status == 401
    r = await client.get("/v1/profiles", headers={"Authorization": "Bearer nope"})
    assert r.status == 401


async def test_profiles(client):
    r = await client.get("/v1/profiles", headers=AUTH)
    keys = {p["key"] for p in await r.json()}
    assert "sephos-zynq" in keys


async def test_lifecycle_and_console(client):
    r = await client.post("/v1/instances", headers=AUTH, json={
        "id": "loqi1", "profile": "tulpa-repro", "cpuMillis": 1500,
        "memoryMib": 512, "ttlSeconds": 300})
    assert r.status == 201, await r.text()
    body = await r.json()
    assert body["cpus"] == 2 and body["running"]

    # Idempotent re-create returns the same box.
    again = await client.post("/v1/instances", headers=AUTH, json={
        "id": "loqi1", "profile": "tulpa-repro", "memoryMib": 512})
    assert again.status == 200

    ws = await client.ws_connect("/v1/instances/loqi1/console", headers=AUTH)
    banner = await ws.receive_bytes(timeout=5)
    assert banner.startswith(b"SephOS login:")
    await ws.send_str('{"type":"resize","cols":120,"rows":40}')
    await ws.send_bytes(b"uname -a")
    assert await ws.receive_bytes(timeout=5) == b"uname -a"
    await ws.close()

    r = await client.delete("/v1/instances/loqi1", headers=AUTH)
    assert (await r.json())["status"] == "terminated"
    assert (await client.get("/v1/instances/loqi1", headers=AUTH)).status == 404


async def test_memory_admission(client):
    r = await client.post("/v1/instances", headers=AUTH, json={
        "profile": "tulpa-dev", "memoryMib": 2048})
    assert r.status == 400  # above the per-host ceiling
    ok = await client.post("/v1/instances", headers=AUTH, json={
        "profile": "tulpa-dev", "memoryMib": 768})
    assert ok.status == 201
    full = await client.post("/v1/instances", headers=AUTH, json={
        "profile": "tulpa-dev", "memoryMib": 512})
    assert full.status == 429


async def test_unknown_profile_404(client):
    r = await client.post("/v1/instances", headers=AUTH, json={"profile": "nope"})
    assert r.status == 404


def test_resolve_bind_host_passthrough_and_fallback(monkeypatch):
    assert agent.resolve_bind_host("127.0.0.1") == "127.0.0.1"
    got = agent.resolve_bind_host("::")
    assert got in ("0.0.0.0", ["0.0.0.0", "::"])  # IPv4 is always served


async def test_console_replays_backlog(client):
    """Output printed before anyone attached (e.g. the Track B kernel's boot
    report, after which it halts) is replayed when the console connects."""
    r = await client.post("/v1/instances", headers=AUTH, json={
        "id": "kern1", "profile": "sephos-track-b", "memoryMib": 256})
    assert r.status == 201, await r.text()
    inst = vmctl.load_instance("kern1")
    with open(inst.console_log, "wb") as fh:
        fh.write(b"SephOS Track B kernel 0.3.0\r\nSEPHOS-TRACKB-BOOT-OK\r\n")
    ws = await client.ws_connect("/v1/instances/kern1/console", headers=AUTH)
    first = await ws.receive_bytes(timeout=5)
    assert b"SEPHOS-TRACKB-BOOT-OK" in first
    await ws.close()
    await client.delete("/v1/instances/kern1", headers=AUTH)
