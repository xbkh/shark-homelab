"""Same-origin console gateway for the private Shark workspace."""

import asyncio
import errno
import json
import logging
import os
from pathlib import Path
import pty
import re
import socket
import time
import xml.etree.ElementTree as ET

from aiohttp import ClientError, ClientSession, ClientTimeout, DummyCookieJar, WSMsgType, web
import libvirt

from desktop import proxy as desktop_proxy, vnc_available, vnc_password
from homelab import HomeLab, load_config, read_secret


ROOT = Path(__file__).resolve().parent
CORE = "http://127.0.0.1:7441"
COMPUTE_PATH = re.compile(r"/api/(session|logout|overview|scenarios(?:/[0-9a-f-]{36}/(?:delete|credentials))?|networks(?:/[a-z][a-z0-9-]{1,18}[a-z0-9]/delete)?|instances(?:/[0-9a-f-]{36}/(?:start|stop|reboot|delete|snapshot|restore|snapshot-delete|backup|backup-restore|backup-delete))?)$")
LOG = logging.getLogger("shark.console")
MONITOR_SOCKET = "/run/shark-diagnostics.sock"
MAINTENANCE_REPORT = Path("/var/lib/shark-maintenance/report.json")
LAB_READS = {"status", "backups", "vpn", "history", "config", "notify"}
VM_PATH = r"{vm:[0-9a-f-]{36}}"


def headers(response, ws_host):
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; base-uri 'none'; object-src 'none'; form-action 'self'; "
        "frame-ancestors 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
        f"connect-src 'self' ws://{ws_host} wss://{ws_host}"
    )


@web.middleware
async def guard(request, handler):
    if request.headers.get("Host") not in request.app["hosts"]:
        return web.json_response({"error": "Host is not permitted."}, status=403)
    same_origin = request.scheme + "://" + request.host
    origin = request.headers.get("Origin")
    upgrade = request.headers.get("Upgrade", "").lower() == "websocket"
    if (upgrade and origin != same_origin) or (request.method == "POST" and origin and origin != same_origin):
        return web.json_response({"error": "Cross-origin request denied."}, status=403)
    try:
        response = await handler(request)
    except (ClientError, TimeoutError):
        response = web.json_response({"error": "The upstream service is unavailable."}, status=503)
    except web.HTTPException as exc:
        response = web.json_response({"error": exc.reason}, status=exc.status)
    if not response.prepared:
        headers(response, request.host)
    return response


def core_cookies(request):
    token = request.cookies.get("shark_cloud")
    return {"shark_cloud": token} if token else {}


async def authenticated(request):
    async with request.app["http"].get(CORE + "/api/session", cookies=core_cookies(request)) as response:
        return response.status == 200 and (await response.json()).get("authenticated") is True


async def compute_api(request):
    if not COMPUTE_PATH.fullmatch(request.path):
        raise web.HTTPNotFound()
    data = await request.read() if request.method == "POST" else None
    incoming_type = request.headers.get("Content-Type", "application/json")
    forward_headers = {"Content-Type": incoming_type}
    if request.remote:
        forward_headers["X-Forwarded-For"] = request.remote
    async with request.app["http"].request(
        request.method, CORE + request.path, data=data, cookies=core_cookies(request),
        headers=forward_headers, allow_redirects=False,
    ) as upstream:
        response = web.Response(body=await upstream.read(), status=upstream.status,
                                content_type="application/json")
        for value in upstream.headers.getall("Set-Cookie", []):
            response.headers.add("Set-Cookie", value)
        return response


async def lab_api(request):
    """Home-lab status, served by the workspace itself under the same session as the console."""
    if not await authenticated(request):
        raise web.HTTPUnauthorized()
    lab = request.app["lab"]
    method, resource, container = request.method, request.match_info.get("resource"), request.match_info.get("container")
    try:
        if container and request.path.endswith("/logs"):
            return web.json_response(await lab.container_logs(container, int(request.query.get("tail", 120))))
        if container and method == "POST":
            await lab.restart_container(container)
            return web.json_response({"ok": True})
        if method == "POST" and resource == "notify/test":
            if not await lab.notify("Shark: test", "Notifications work.", 3, ["bell"]):
                raise web.HTTPBadGateway(reason="The notification could not be sent. Check the ntfy topic and server.")
            return web.json_response({"ok": True})
        if method == "GET" and resource in LAB_READS:
            if resource == "status":
                return web.json_response(await lab.collect())
            if resource == "history":
                return web.json_response(list(lab.history))
            if resource == "backups":
                return web.json_response(await asyncio.to_thread(lab.backups))
            if resource == "vpn":
                return web.json_response(await lab.vpn())
            if resource == "config":
                return web.json_response(lab.public_config())
            return web.json_response(lab.notify_status())
    except ValueError as error:
        raise web.HTTPBadRequest(reason=str(error)) from None
    except PermissionError as error:
        raise web.HTTPForbidden(reason=str(error)) from None
    except RuntimeError as error:
        raise web.HTTPBadGateway(reason=str(error)) from None
    raise web.HTTPNotFound()


async def desktop_status(request):
    if not await authenticated(request):
        raise web.HTTPUnauthorized()
    host, port, password_file = request.app["desktop"]
    return web.json_response({"available": await vnc_available(host, port),
                              "configured": bool(vnc_password(password_file))})


async def desktop_credentials(request):
    if not await authenticated(request):
        raise web.HTTPUnauthorized()
    password = vnc_password(request.app["desktop"][2])
    if not password:
        raise web.HTTPNotFound(reason="No desktop password is configured.")
    return web.json_response({"password": password})


async def desktop_socket(request):
    """Remote desktop of the host: the noVNC client reaches a loopback VNC server through this bridge."""
    if not await authenticated(request):
        raise web.HTTPUnauthorized()
    host, port, _ = request.app["desktop"]
    active = request.app["connections"]
    if "desktop" in active:
        raise web.HTTPConflict(reason="The desktop is already open in another window. Close it first.")
    active.add("desktop")
    try:
        LOG.info("opened host desktop")
        return await desktop_proxy(request, host, port, authenticated)
    finally:
        active.discard("desktop")
        LOG.info("closed host desktop")


async def lab_lifecycle(app):
    await app["lab"].start()
    yield
    await app["lab"].stop()


async def monitoring_api(request):
    if not await authenticated(request):
        raise web.HTTPUnauthorized()
    on_demand = request.method == "POST"
    if on_demand:
        if request.headers.get("Origin") != f"{request.scheme}://{request.host}":
            raise web.HTTPForbidden(reason="Same-origin requests are required.")
        run = request.app["monitor_run"]
        if run["busy"] or time.monotonic() < run["next"]:
            raise web.HTTPTooManyRequests(reason="Wait a moment before running diagnostics again.")
        run["busy"] = True
    try:
        async with asyncio.timeout(55 if on_demand else 5):
            reader, writer = await asyncio.open_unix_connection(MONITOR_SOCKET, limit=262144)
            try:
                writer.write(b"probe\n" if on_demand else b"status\n")
                await writer.drain()
                return web.json_response(json.loads(await reader.readline()))
            finally:
                writer.close()
    except (OSError, TimeoutError, ValueError):
        raise web.HTTPServiceUnavailable(reason="Shark diagnostics are temporarily unavailable.")
    finally:
        if on_demand:
            run["busy"] = False
            run["next"] = time.monotonic() + 15


async def maintenance_api(request):
    if not await authenticated(request):
        raise web.HTTPUnauthorized()
    try:
        report = await asyncio.to_thread(MAINTENANCE_REPORT.read_text, encoding="utf-8")
        return web.json_response(json.loads(report))
    except (OSError, ValueError):
        raise web.HTTPServiceUnavailable(reason="The maintenance report is unavailable.")


async def managed_guest(request):
    if not await authenticated(request):
        raise web.HTTPUnauthorized()
    async with request.app["http"].get(CORE + "/api/overview", cookies=core_cookies(request)) as response:
        if response.status != 200:
            raise web.HTTPServiceUnavailable()
        data = await response.json()
    guest = next((vm for vm in data["instances"] if vm["id"] == request.match_info["vm"]), None)
    if guest is None:
        raise web.HTTPNotFound(reason="Instance is outside this workspace.")
    if guest["state"] not in ("running", "rebooting"):
        raise web.HTTPConflict(reason="Start the instance before opening its console.")
    return guest


def open_graphics(vm_id):
    connection = libvirt.open("qemu:///system")
    try:
        domain = connection.lookupByUUIDString(vm_id)
        if not domain.isActive():
            raise RuntimeError("Guest is inactive.")
        graphics = ET.fromstring(domain.XMLDesc()).findall("./devices/graphics")
        if not graphics or graphics[0].get("type") != "vnc" or graphics[0].find("listen[@type='none']") is None:
            raise ValueError("This instance has no private graphics device.")
        fd = domain.openGraphicsFD(0, libvirt.VIR_DOMAIN_OPEN_GRAPHICS_SKIPAUTH)
        return socket.socket(fileno=fd)
    finally:
        connection.close()


async def read_pty(fd):
    loop = asyncio.get_running_loop()
    pending = loop.create_future()

    def ready():
        if pending.done():
            return
        try:
            pending.set_result(os.read(fd, 16384))
        except OSError as exc:
            if exc.errno == errno.EIO:
                pending.set_result(b"")
            elif exc.errno != errno.EAGAIN:
                pending.set_exception(exc)

    loop.add_reader(fd, ready)
    try:
        return await pending
    finally:
        loop.remove_reader(fd)


async def write_pty(fd, data):
    loop = asyncio.get_running_loop()
    while data:
        try:
            data = data[os.write(fd, data):]
        except BlockingIOError:
            ready = loop.create_future()
            loop.add_writer(fd, lambda: not ready.done() and ready.set_result(None))
            try:
                await ready
            finally:
                loop.remove_writer(fd)


async def console(request):
    guest = await managed_guest(request)
    mode = request.match_info["mode"]
    active = request.app["connections"]
    ident = guest["id"]
    if ident in active or len(active) >= 4:
        raise web.HTTPConflict(reason="An existing console must be disconnected first.")
    active.add(ident)
    graphic_socket = writer = process = master = None
    tasks = []
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=65536, protocols=("binary",))
    try:
        if mode == "graphics":
            try:
                graphic_socket = await asyncio.to_thread(open_graphics, ident)
                reader, writer = await asyncio.open_connection(sock=graphic_socket)
            except ValueError as exc:
                raise web.HTTPConflict(reason=str(exc)) from None
            except (libvirt.libvirtError, OSError, RuntimeError):
                raise web.HTTPServiceUnavailable(reason="The graphics device could not be opened.") from None

            async def read():
                return await reader.read(65536)

            async def write(data):
                writer.write(data)
                await writer.drain()
        else:
            master, slave = pty.openpty()
            os.set_blocking(master, False)
            try:
                process = await asyncio.create_subprocess_exec(
                    "virsh", "--connect", "qemu:///system", "console", ident, "--safe",
                    stdin=slave, stdout=slave, stderr=slave,
                    env={**os.environ, "TERM": "xterm-256color", "LC_ALL": "C"},
                    start_new_session=True,
                )
            finally:
                os.close(slave)

            async def read():
                return await read_pty(master)

            async def write(data):
                await write_pty(master, data)

        headers(ws, request.host)
        await ws.prepare(request)
        LOG.info("opened %s console for %s", mode, ident)

        async def to_browser():
            while data := await read():
                await ws.send_bytes(data)

        async def to_guest():
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    await write(msg.data)
                else:
                    return

        async def session_watch():
            while True:
                await asyncio.sleep(10)
                if not await authenticated(request):
                    return

        tasks = [asyncio.create_task(fn()) for fn in (to_browser, to_guest, session_watch)]
        await asyncio.wait(tasks, timeout=1800, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if writer:
            writer.close()
        elif graphic_socket:
            graphic_socket.close()
        if master is not None:
            os.close(master)
        if process and process.returncode is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.wait(), timeout=3)
            except TimeoutError:
                process.kill()
                await process.wait()
        active.discard(ident)
        if ws.prepared:
            await ws.close()
            LOG.info("closed %s console for %s", mode, ident)
    return ws


async def index(request):
    return web.FileResponse(ROOT / "static" / "index.html")


async def demo(request):
    return web.FileResponse(ROOT / "demo" / "index.html")


async def asset(request):
    name = request.match_info["name"]
    if name not in {"app.js", "styles.css", "favicon.svg", "hero.webp", "display.woff2", "body.woff2",
                    "console.js", "demo.js", "manifest.webmanifest", "sw.js", "icon-180.png", "icon-192.png",
                    "icon-512.png"}:
        raise web.HTTPNotFound()
    response = web.FileResponse(ROOT / ("demo" if request.path.startswith("/demo/") else "static") / name)
    if name == "manifest.webmanifest":
        response.content_type = "application/manifest+json"
    elif name == "sw.js":
        response.content_type = "application/javascript"
        response.headers["Service-Worker-Allowed"] = "/"
    return response


async def http_client(app):
    async with ClientSession(timeout=ClientTimeout(total=15), cookie_jar=DummyCookieJar()) as session:
        app["http"] = session
        yield


def main():
    logging.basicConfig(level=logging.INFO)
    bind = os.environ["SHARK_CLOUD_BIND"]
    port = int(os.environ.get("SHARK_CLOUD_PORT", "7440"))
    app = web.Application(middlewares=[guard], client_max_size=4096)
    app["hosts"] = {f"{bind}:{port}", f"localhost:{port}", f"127.0.0.1:{port}"}
    app["hosts"].update(filter(None, os.environ.get("SHARK_CLOUD_HOSTS", "").split(",")))
    app["lab"] = HomeLab(
        load_config(os.environ.get("SHARK_HOMELAB_CONFIG", "/etc/shark-cloud/homelab.json")),
        ntfy_topic=read_secret(os.environ.get("SHARK_NTFY_TOPIC_FILE", "/etc/shark-cloud/ntfy-topic")),
        netbird_token=read_secret(os.environ.get("SHARK_NETBIRD_TOKEN_FILE", "/etc/shark-cloud/netbird-token")),
        healthcheck_url=read_secret(os.environ.get("SHARK_HEALTHCHECK_URL_FILE", "/etc/shark-cloud/healthcheck-url")))
    app["monitor_run"] = {"busy": False, "next": 0}
    vnc_host, _, vnc_port = os.environ.get("SHARK_DESKTOP_VNC", "127.0.0.1:5900").rpartition(":")
    if vnc_host not in ("127.0.0.1", "localhost"):
        raise ValueError("The desktop VNC server must listen on loopback.")
    app["desktop"] = (vnc_host, int(vnc_port), os.environ.get("SHARK_DESKTOP_PASSWORD_FILE", "/etc/shark-cloud/desktop-password"))
    app["connections"] = set()
    app.cleanup_ctx.append(http_client)
    app.cleanup_ctx.append(lab_lifecycle)
    app.router.add_get("/", index)
    app.router.add_get("/demo/", demo)
    app.router.add_get("/demo/{name}", asset)
    app.router.add_get("/vendor/novnc/core/{file:.*}", novnc_core)
    app.router.add_static("/vendor/novnc/vendor/", "/usr/share/novnc/vendor")
    app.router.add_static("/vendor/xterm/", "/usr/share/javascript/xterm")
    app.router.add_get(r"/api/homelab/containers/{container:[A-Za-z0-9_.-]{1,128}}/logs", lab_api)
    app.router.add_post(r"/api/homelab/containers/{container:[A-Za-z0-9_.-]{1,128}}/restart", lab_api)
    app.router.add_post(r"/api/homelab/{resource:notify/test}", lab_api)
    app.router.add_get("/api/homelab/{resource}", lab_api)
    app.router.add_get("/api/monitoring/status", monitoring_api)
    app.router.add_post("/api/monitoring/run", monitoring_api)
    app.router.add_get("/api/maintenance/status", maintenance_api)
    app.router.add_get("/api/desktop/status", desktop_status)
    app.router.add_get("/api/desktop/credentials", desktop_credentials)
    app.router.add_get("/ws/desktop", desktop_socket)
    app.router.add_get(f"/ws/{VM_PATH}/{{mode:graphics|serial}}", console)
    app.router.add_route("GET", "/api/{tail:.*}", compute_api)
    app.router.add_route("POST", "/api/{tail:.*}", compute_api)
    app.router.add_get("/{name}", asset)
    web.run_app(app, host=bind, port=port, access_log=None)


async def novnc_core(request):
    base = Path("/usr/share/novnc/core").resolve()
    file = (base / request.match_info["file"]).resolve()
    if not file.is_relative_to(base) or not file.is_file() or file.suffix != ".js":
        raise web.HTTPNotFound()
    return web.FileResponse(file)


if __name__ == "__main__":
    main()
