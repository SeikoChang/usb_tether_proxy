"""Unit test suite for mac.bridge_core (including end-to-end integration)."""

import asyncio
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(
    0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../iphone"))
)
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../mac")))

from bridge_core import (  # noqa: E402 # type: ignore
    BridgeConfig,
    HttpToSocks5Bridge,
    MacSystemProxyManager,
)  # pylint: disable=import-error, wrong-import-position

from socks5_core import (  # noqa: E402 # type: ignore
    ServerConfig,
    Socks5Server,
)  # pylint: disable=import-error, wrong-import-position


class TestMacBridgeUnit(unittest.TestCase):
    """Tests HTTP target parsing and macOS network service detection."""

    def test_parse_http_target_connect(self) -> None:
        """Verifies CONNECT target without port defaults to 443."""
        host, port, path = HttpToSocks5Bridge.parse_http_target("CONNECT", "apple.com")
        self.assertEqual((host, port, path), ("apple.com", 443, ""))

    def test_parse_http_target_get(self) -> None:
        """Verifies GET target with explicit port and path is parsed correctly."""
        host, port, path = HttpToSocks5Bridge.parse_http_target(
            "GET", "http://example.com:8080/api/v1/status?ok=1"
        )
        self.assertEqual(
            (host, port, path), ("example.com", 8080, "/api/v1/status?ok=1")
        )

    @patch("shutil.which", return_value="/usr/sbin/networksetup")
    @patch("platform.system", return_value="Darwin")
    @patch("subprocess.run")
    def test_detect_iphone_service(self, mock_run, _mock_sys, _mock_which) -> None:
        """Verifies iPhone USB network service is detected from mocked output."""
        mock_run.return_value.stdout = (
            "An asterisk (*) denotes that a network service is disabled.\n"
            "Wi-Fi\n"
            "*Bluetooth PAN\n"
            "iPhone USB 2\n"
        )
        mgr = MacSystemProxyManager("127.0.0.1", 8080)
        self.assertEqual(mgr.service_name, "iPhone USB 2")


class TestEndToEndBridgeIntegration(unittest.IsolatedAsyncioTestCase):
    """Integration test chaining Mac HTTP Bridge -> iPhone SOCKS5 -> Target."""

    async def asyncSetUp(self) -> None:
        """Sets up mock target, SOCKS5, and bridge servers for integration testing."""
        # 1. Mock target server
        self.target_server = await asyncio.start_server(
            self._target_handler, "127.0.0.1", 0
        )
        self.target_port = self.target_server.sockets[0].getsockname()[1]

        # 2. Mock iPhone SOCKS5 server
        self.socks_cfg = ServerConfig(
            host="127.0.0.1",
            port=0,
            username="u1",
            password="p1",
            enable_monitor=False,
            log_level="ERROR",
        )
        self.socks_srv = Socks5Server(self.socks_cfg)
        self.socks_listener = await asyncio.start_server(
            self.socks_srv.handle_client, "127.0.0.1", 0
        )
        self.socks_port = self.socks_listener.sockets[0].getsockname()[1]

        # 3. Mac HTTP Bridge pointing to the mock iPhone SOCKS5 server
        self.bridge_cfg = BridgeConfig(
            local_host="127.0.0.1",
            local_port=0,
            iphone_ip="127.0.0.1",
            iphone_port=self.socks_port,
            username="u1",
            password="p1",
            auto_proxy=False,
            log_level="ERROR",
        )
        self.bridge = HttpToSocks5Bridge(self.bridge_cfg)
        self.bridge_listener = await asyncio.start_server(
            self.bridge.handle_client, "127.0.0.1", 0
        )
        self.bridge_port = self.bridge_listener.sockets[0].getsockname()[1]

    async def asyncTearDown(self) -> None:
        """Closes all test servers and waits for them to shut down."""
        for srv in (
            self.bridge_listener,
            self.socks_listener,
            self.target_server,
        ):
            srv.close()
            await srv.wait_closed()

    @staticmethod
    async def _target_handler(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Echo handler that prefixes received data with TARGET_ACK:."""
        data = await reader.read(1024)
        writer.write(b"TARGET_ACK:" + data)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async def test_http_connect_tunnel(self) -> None:
        """Tests HTTP CONNECT request flowing through Mac Bridge and SOCKS5 Server."""
        reader, writer = await asyncio.open_connection("127.0.0.1", self.bridge_port)
        connect_req = (
            f"CONNECT 127.0.0.1:{self.target_port} HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{self.target_port}\r\n\r\n"
        ).encode("utf-8")
        writer.write(connect_req)
        await writer.drain()

        status_line = await reader.readuntil(b"\r\n\r\n")
        self.assertIn(b"200 Connection Established", status_line)

        writer.write(b"PAYLOAD_VIA_TUNNEL")
        await writer.drain()
        resp = await reader.read(1024)
        self.assertEqual(resp, b"TARGET_ACK:PAYLOAD_VIA_TUNNEL")

        writer.close()
        await writer.wait_closed()


if __name__ == "__main__":
    unittest.main(verbosity=2)
