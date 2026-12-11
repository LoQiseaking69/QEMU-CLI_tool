"""HTTP + WebSocket agent that exposes vmctl to a remote control plane (LoQi).

Run it on a KVM-capable host (homelab box, bare-metal server):

    export QEMU_AGENT_TOKEN=$(openssl rand -hex 32)
    qemu-cli agent serve --host 0.0.0.0 --port 8787 \
        --tls-cert /etc/qemu-agent/tls.crt --tls-key /etc/qemu-agent/tls.key

API (every route except /v1/health needs ``Authorization: Bearer <token>``):

    GET    /v1/health                     host summary (no auth; no secrets)
    GET    /v1/profiles                   bootable profiles and whether installed
    GET    /v1/instances                  live instances
    POST   /v1/instances                  boot one (idempotent on "id")
    GET    /v1/instances/{id}             one instance
    DELETE /v1/instances/{id}             tear it down
    GET    /v1/instances/{id}/console     WebSocket ⇄ serial console (binary)

Limits: QEMU_AGENT_MAX_INSTANCES (default 8), QEMU_AGENT_MAX_MEMORY_MIB
(default: 75% of host RAM), QEMU_AGENT_MAX_CPUS per instance (default: host
CPUs), QEMU_AGENT_MAX_TTL (default 86400).
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import ssl
from typing import Any, Dict, Optional

try:
    from aiohttp import WSMsgType, web
except ImportError:  # pragma: no cover - exercised only without the extra
    web = None  # type: ignore[assignment]

from qemu_cli_tool import __version__, vmctl

log = logging.getLogger("qemu-agent")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, ""))
    except ValueError:
        return default


def _host_memory_mib() -> int:
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 8192


class Limits:
    def __init__(self) -> None:
        self.max_instances = _env_int("QEMU_AGENT_MAX_INSTANCES", 8)
        self.max_memory_mib = _env_int(
            "QEMU_AGENT_MAX_MEMORY_MIB", int(_host_memory_mib() * 0.75))
        self.max_cpus = _env_int("QEMU_AGENT_MAX_CPUS", os.cpu_count() or 1)
        self.max_ttl = _env_int("QEMU_AGENT_MAX_TTL", 86400)


def _json_error(status: int, message: str) -> "web.Response":
    return web.json_response({"error": message}, status=status)


def make_app(token: str, limits: Optional[Limits] = None,
             reap_interval: float = 30.0) -> "web.Application":
    if web is None:
        raise SystemExit(
            "The agent needs aiohttp: pip install 'qemu-cli-tool[agent]'")
    if not token or len(token) < 16:
        raise SystemExit("QEMU_AGENT_TOKEN must be set to at least 16 characters.")
    limits = limits or Limits()
    expected = f"Bearer {token}".encode()
    lock = asyncio.Lock()

    @web.middleware
    async def auth(request: web.Request, handler):
        if request.path == "/v1/health":
            return await handler(request)
        given = request.headers.get("Authorization", "").encode()
        if not hmac.compare_digest(given, expected):
            return _json_error(401, "Missing or invalid bearer token.")
        return await handler(request)

    @web.middleware
    async def errors(request: web.Request, handler):
        try:
            return await handler(request)
        except vmctl.VmError as exc:
            return _json_error(exc.status, str(exc))
        except web.HTTPException:
            raise
        except Exception:  # pragma: no cover - defensive
            log.exception("unhandled error on %s", request.path)
            return _json_error(500, "Internal agent error.")

    async def health(_req: web.Request) -> web.Response:
        summary = vmctl.host_summary()
        # Keep paths out of the unauthenticated answer.
        summary.pop("vm_dir", None)
        summary.pop("state_dir", None)
        return web.json_response({"ok": True, "version": __version__, **summary})

    async def profiles(_req: web.Request) -> web.Response:
        loaded = await asyncio.to_thread(vmctl.load_profiles)
        return web.json_response([p.public() for p in loaded.values()])

    async def list_instances(_req: web.Request) -> web.Response:
        insts = await asyncio.to_thread(vmctl.list_instances)
        return web.json_response([i.public() for i in insts])

    async def get_instance(req: web.Request) -> web.Response:
        inst = await asyncio.to_thread(vmctl.load_instance, req.match_info["id"])
        return web.json_response(inst.public())

    async def create_instance(req: web.Request) -> web.Response:
        try:
            body: Dict[str, Any] = await req.json()
        except (json.JSONDecodeError, ValueError):
            return _json_error(400, "Body must be JSON.")
        if not isinstance(body, dict):
            return _json_error(400, "Body must be a JSON object.")
        profile = str(body.get("profile", ""))
        await asyncio.to_thread(vmctl.get_profile, profile)  # 404 before limits
        cpus = body.get("cpus")
        if cpus is None and body.get("cpuMillis") is not None:
            cpus = max(1, -(-int(body["cpuMillis"]) // 1000))  # ceil
        cpus = vmctl.bounded_int(cpus or 2, "CPU count", 1, limits.max_cpus)
        memory = vmctl.bounded_int(
            body.get("memoryMib", 2048), "Memory (MiB)", 128, limits.max_memory_mib)
        ttl = vmctl.bounded_int(
            body.get("ttlSeconds", 3600), "TTL (seconds)", 60, limits.max_ttl)
        ssh_keys = body.get("sshPublicKeys") or []
        if not isinstance(ssh_keys, list) or not all(isinstance(k, str) for k in ssh_keys):
            return _json_error(400, "sshPublicKeys must be a list of strings.")
        user_data = body.get("userData")
        if user_data is not None and (not isinstance(user_data, str) or len(user_data) > 65536):
            return _json_error(400, "userData must be a string under 64 KiB.")

        async with lock:  # serialize admission so limits can't be raced
            live = [i for i in await asyncio.to_thread(vmctl.list_instances) if i.alive()]
            if body.get("id") and any(i.id == body["id"] for i in live):
                inst = next(i for i in live if i.id == body["id"])
                return web.json_response(inst.public(), status=200)
            if len(live) >= limits.max_instances:
                return _json_error(429, "Host is at its instance limit.")
            used = sum(i.memory_mib for i in live)
            if used + memory > limits.max_memory_mib:
                return _json_error(
                    429, f"Not enough memory on host ({limits.max_memory_mib - used} MiB free).")
            inst = await asyncio.to_thread(
                vmctl.create_instance, profile,
                instance_id=body.get("id"), cpus=cpus, memory_mib=memory,
                ttl_seconds=ttl, network=body.get("network"),
                labels=body.get("labels") or {}, ssh_keys=ssh_keys,
                user_data=user_data)
        log.info("created %s (%s) cpus=%s mem=%s ttl=%s", inst.id, profile, cpus, memory, ttl)
        return web.json_response(inst.public(), status=201)

    async def delete_instance(req: web.Request) -> web.Response:
        inst = await asyncio.to_thread(vmctl.destroy_instance, req.match_info["id"])
        log.info("destroyed %s", inst.id)
        return web.json_response({"id": inst.id, "status": "terminated"})

    async def console(req: web.Request) -> web.StreamResponse:
        inst = await asyncio.to_thread(vmctl.load_instance, req.match_info["id"])
        if not inst.alive():
            return _json_error(409, "Instance is not running.")
        try:
            reader, writer = await asyncio.open_unix_connection(inst.console_socket)
        except OSError as exc:
            return _json_error(502, f"Console unavailable: {exc}")
        ws = web.WebSocketResponse(heartbeat=25, max_msg_size=1 << 20)
        await ws.prepare(req)
        # Replay what the guest printed before this connection (the serial
        # socket itself only carries output produced while someone listens).
        backlog = await asyncio.to_thread(vmctl.console_backlog, inst)
        if backlog:
            await ws.send_bytes(backlog)

        async def pump_out() -> None:
            try:
                while True:
                    chunk = await reader.read(4096)
                    if not chunk:
                        break
                    await ws.send_bytes(chunk)
            finally:
                await ws.close()

        out_task = asyncio.create_task(pump_out())
        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    writer.write(msg.data)
                elif msg.type == WSMsgType.TEXT:
                    # JSON control frames ({"type":"resize"}) are accepted and
                    # ignored: a serial line has no window size. Anything else
                    # is treated as keyboard input.
                    if not msg.data.startswith('{"type"'):
                        writer.write(msg.data.encode())
                else:
                    break
                await writer.drain()
        finally:
            out_task.cancel()
            writer.close()
        return ws

    async def reaper(app: web.Application) -> None:
        while True:
            await asyncio.sleep(reap_interval)
            try:
                reaped = await asyncio.to_thread(vmctl.reap)
                for rid in reaped:
                    log.info("reaped %s", rid)
            except Exception:  # pragma: no cover - keep the loop alive
                log.exception("reap failed")

    async def start_reaper(app: web.Application) -> None:
        app["reaper"] = asyncio.create_task(reaper(app))

    async def stop_reaper(app: web.Application) -> None:
        app["reaper"].cancel()

    app = web.Application(middlewares=[errors, auth], client_max_size=256 * 1024)
    app.router.add_get("/v1/health", health)
    app.router.add_get("/v1/profiles", profiles)
    app.router.add_get("/v1/instances", list_instances)
    app.router.add_post("/v1/instances", create_instance)
    app.router.add_get("/v1/instances/{id}", get_instance)
    app.router.add_delete("/v1/instances/{id}", delete_instance)
    app.router.add_get("/v1/instances/{id}/console", console)
    if reap_interval > 0:
        app.on_startup.append(start_reaper)
        app.on_cleanup.append(stop_reaper)
    return app


def resolve_bind_host(host: str):
    """"::" means both stacks. asyncio binds "::" with IPV6_V6ONLY, so IPv4
    clients (e.g. Railway's healthcheck) would be refused; bind 0.0.0.0 and ::
    as two sockets instead, or IPv4 alone where IPv6 is disabled."""
    if host != "::":
        return host
    import socket

    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
            s.bind(("::", 0))
        return ["0.0.0.0", "::"]
    except OSError:
        log.warning("IPv6 unavailable; binding 0.0.0.0 only")
        return "0.0.0.0"


def serve(host: str = "127.0.0.1", port: int = 8787,
          tls_cert: Optional[str] = None, tls_key: Optional[str] = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    token = os.environ.get("QEMU_AGENT_TOKEN", "")
    app = make_app(token)
    host = resolve_bind_host(host)
    ssl_ctx = None
    if tls_cert and tls_key:
        ssl_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ssl_ctx.load_cert_chain(tls_cert, tls_key)
    elif host not in ("127.0.0.1", "localhost", "::1"):  # str or list of hosts
        log.warning("Serving on %s without TLS: put the agent behind a TLS "
                    "proxy or pass --tls-cert/--tls-key.", host)
    web.run_app(app, host=host, port=port, ssl_context=ssl_ctx, print=None)
