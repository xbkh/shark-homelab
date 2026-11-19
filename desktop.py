"""Remote desktop of the host: a WebSocket bridge to a loopback-only VNC server.

The browser speaks noVNC. This module only moves bytes between the WebSocket and the local VNC port,
after the gateway has checked the console session and the page origin.
"""

import asyncio
from pathlib import Path

from aiohttp import WSMsgType, web

MAX_SESSION_SECONDS = 1800


async def vnc_available(host, port, timeout=1.5):
    """True when something accepts connections on the VNC port."""
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    return True


def vnc_password(path):
    """The password of the desktop VNC server, kept in a file only the service can read."""
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


async def proxy(request, host, port, still_signed_in, seconds=MAX_SESSION_SECONDS):
    """Bridge one browser WebSocket to the VNC server until either side closes."""
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 3)
    except (OSError, asyncio.TimeoutError):
        raise web.HTTPServiceUnavailable(reason="The desktop sharing service is not running.") from None
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=262144, protocols=("binary",))
    await ws.prepare(request)

    async def to_browser():
        while data := await reader.read(65536):
            await ws.send_bytes(data)

    async def to_desktop():
        async for message in ws:
            if message.type != WSMsgType.BINARY:
                return
            writer.write(message.data)
            await writer.drain()

    async def session_watch():
        while True:
            await asyncio.sleep(10)
            if not await still_signed_in(request):
                return

    tasks = [asyncio.create_task(function()) for function in (to_browser, to_desktop, session_watch)]
    try:
        await asyncio.wait(tasks, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        writer.close()
        if not ws.closed:
            await ws.close()
    return ws
