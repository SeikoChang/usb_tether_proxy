"""Unit test suite for iphone.socks5_core."""

import asyncio
import os
import socket
import struct
import sys
import unittest

sys.path.insert(
    0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../iphone"))
)
from socks5_core import ServerConfig, Socks5Server, TrafficStats  # type: ignore # noqa: E402


class TestSocks5Server(unittest.IsolatedAsyncioTestCase):
    """Tests SOCKS5 authentication, error handling, and TCP payload tunneling."""

    async def asyncSetUp(self) -> None:
        """Sets up echo server and SOCKS5 proxy server for testing."""
        self.echo_server = await asyncio.start_server(
            self._echo_handler, "127.0.0.1", 0
        )
        self.echo_port = self.echo_server.sockets[0].getsockname()[1]

        self.config = ServerConfig(
            host="127.0.0.1",
            port=0,
            username="testuser",
            password="testpassword",
            enable_monitor=False,
            log_level="ERROR",
        )
        self.proxy = Socks5Server(self.config)
        self.proxy_server = await asyncio.start_server(
            self.proxy.handle_client, "127.0.0.1", 0
        )
        self.proxy_port = self.proxy_server.sockets[0].getsockname()[1]

    async def asyncTearDown(self) -> None:
        """Closes proxy and echo servers after each test."""
        self.proxy_server.close()
        await self.proxy_server.wait_closed()
        self.echo_server.close()
        await self.echo_server.wait_closed()

    @staticmethod
    async def _echo_handler(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Echoes received data back to the client with ECHO: prefix."""
        data = await reader.read(1024)
        writer.write(b"ECHO:" + data)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    def test_format_bytes(self) -> None:
        """Verifies byte formatting helper across units."""
        self.assertEqual(TrafficStats.format_bytes(512).strip(), "512.00 B")
        self.assertEqual(TrafficStats.format_bytes(1024).strip(), "1.00 KB")
        self.assertEqual(TrafficStats.format_bytes(1048576).strip(), "1.00 MB")

    async def test_auth_failure(self) -> None:
        """Verifies invalid RFC 1929 credentials are rejected."""
        reader, writer = await asyncio.open_connection("127.0.0.1", self.proxy_port)
        writer.write(b"\x05\x01\x02")
        await writer.drain()
        self.assertEqual(await reader.readexactly(2), b"\x05\x02")

        writer.write(b"\x01\x08testuser\x05wrong")
        await writer.drain()
        self.assertEqual(await reader.readexactly(2), b"\x01\x01")
        writer.close()
        await writer.wait_closed()

    async def test_valid_tunnel_flow(self) -> None:
        """Verifies full end-to-end SOCKS5 handshake, auth, and TCP relay."""
        reader, writer = await asyncio.open_connection("127.0.0.1", self.proxy_port)
        writer.write(b"\x05\x01\x02")
        await writer.drain()
        self.assertEqual(await reader.readexactly(2), b"\x05\x02")

        writer.write(b"\x01\x08testuser\x0ctestpassword")
        await writer.drain()
        self.assertEqual(await reader.readexactly(2), b"\x01\x00")

        ip_bytes = socket.inet_aton("127.0.0.1")
        port_bytes = struct.pack("!H", self.echo_port)
        writer.write(b"\x05\x01\x00\x01" + ip_bytes + port_bytes)
        await writer.drain()

        rep = await reader.readexactly(10)
        self.assertEqual(rep[:2], b"\x05\x00")

        writer.write(b"HELLO_IPHONE")
        await writer.drain()
        response = await reader.read(1024)
        self.assertEqual(response, b"ECHO:HELLO_IPHONE")
        self.assertGreater(self.proxy.stats.bytes_up, 0)
        self.assertGreater(self.proxy.stats.bytes_down, 0)

        writer.close()
        await writer.wait_closed()


if __name__ == "__main__":
    unittest.main(verbosity=2)
