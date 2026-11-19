"""The desktop bridge moves bytes between a WebSocket and a local TCP server, and nothing else."""

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    from aiohttp import ClientSession, WSMsgType, web
    from aiohttp.test_utils import TestServer
    import desktop
except ImportError as error:  # pragma: no cover
    raise unittest.SkipTest(f"aiohttp is required: {error}")


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.received = []

        async def echo(reader, writer):
            writer.write(b"RFB 003.008\n")
            await writer.drain()
            while data := await reader.read(1024):
                self.received.append(data)
                writer.write(data.upper())
                await writer.drain()
            writer.close()

        self.vnc = await asyncio.start_server(echo, "127.0.0.1", 0)
        self.port = self.vnc.sockets[0].getsockname()[1]
        self.signed_in = True

        async def still_signed_in(request):
            return self.signed_in

        async def bridge(request):
            return await desktop.proxy(request, "127.0.0.1", self.port, still_signed_in)

        async def closed_bridge(request):
            return await desktop.proxy(request, "127.0.0.1", 1, still_signed_in)

        app = web.Application()
        app.router.add_get("/ws", bridge)
        app.router.add_get("/closed", closed_bridge)
        self.server = TestServer(app)
        await self.server.start_server()
        self.client = ClientSession()

    async def asyncTearDown(self):
        await self.client.close()
        await self.server.close()
        self.vnc.close()
        await self.vnc.wait_closed()

    async def test_bytes_flow_both_ways(self):
        async with self.client.ws_connect(self.server.make_url("/ws"), protocols=("binary",)) as ws:
            greeting = await ws.receive(timeout=3)
            self.assertEqual(greeting.data, b"RFB 003.008\n")
            await ws.send_bytes(b"hello")
            reply = await ws.receive(timeout=3)
            self.assertEqual(reply.data, b"HELLO")
        self.assertEqual(self.received, [b"hello"])

    async def test_text_frames_end_the_session(self):
        async with self.client.ws_connect(self.server.make_url("/ws"), protocols=("binary",)) as ws:
            await ws.receive(timeout=3)
            await ws.send_str("not binary")
            closing = await ws.receive(timeout=3)
            self.assertIn(closing.type, (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.CLOSING))

    async def test_missing_server_gives_a_clear_error(self):
        response = await self.client.get(self.server.make_url("/closed"))
        self.assertEqual(response.status, 503)

    async def test_availability_probe(self):
        self.assertTrue(await desktop.vnc_available("127.0.0.1", self.port))
        self.assertFalse(await desktop.vnc_available("127.0.0.1", 1))


class PasswordTests(unittest.TestCase):
    def test_password_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "vnc"
            path.write_text("abcd1234\n")
            self.assertEqual(desktop.vnc_password(path), "abcd1234")
        self.assertEqual(desktop.vnc_password("/nonexistent/file"), "")


if __name__ == "__main__":
    unittest.main()
