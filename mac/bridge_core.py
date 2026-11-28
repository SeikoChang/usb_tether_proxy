"""macOS Local HTTP-to-SOCKS5 Bridge & System Proxy Manager Core Module.

Bridges local unauthenticated HTTP/HTTPS proxy requests into an authenticated
RFC 1929 SOCKS5 tunnel over USB to an iPhone, managing macOS `networksetup`
proxy states with crash-safe restoration.

Compatibility: Python 3.8+
"""

import asyncio
from dataclasses import dataclass
import logging
import platform
import shutil
import socket
import struct
import subprocess
import sys
from typing import List, Optional, Tuple

BUFFER_SIZE = 65536
MAX_HEADER_SIZE = 65536
UPSTREAM_TIMEOUT = 10.0


@dataclass
class BridgeConfig:
    """Configuration parameters for the macOS HTTP-to-SOCKS5 bridge."""

    local_host: str = "127.0.0.1"
    local_port: int = 8080
    iphone_ip: str = "172.20.10.1"
    iphone_port: int = 1080
    username: str = "admin"
    password: str = "password123"
    service_name: Optional[str] = None
    auto_proxy: bool = True
    log_level: str = "INFO"


class MacSystemProxyManager:
    """Manages macOS network service HTTP/HTTPS proxy configurations safely."""

    def __init__(self, host: str, port: int, service_name: Optional[str] = None):
        """Initializes proxy manager with host, port, and optional service name."""
        self.host = host
        self.port = port
        self.logger = logging.getLogger("MacProxyMgr")
        self.service_name = service_name or self.detect_iphone_service()
        self._is_enabled = False

    def detect_iphone_service(self) -> Optional[str]:
        """Auto-detect the active iPhone USB network service name."""
        if platform.system() != "Darwin" or not shutil.which("networksetup"):
            return None
        try:
            res = subprocess.run(
                ["networksetup", "-listallnetworkservices"],
                capture_output=True,
                text=True,
                check=True,
            )
            for line in res.stdout.splitlines():
                clean = line.strip()
                if not clean or clean.startswith("*"):
                    continue
                if "iphone" in clean.lower() and "usb" in clean.lower():
                    return clean
        except subprocess.SubprocessError as exc:
            self.logger.debug("Failed to query network services: %s", exc)
        return None

    def enable(self) -> bool:
        """Enable HTTP and HTTPS proxies on the target network service."""
        if not self.service_name:
            self.logger.warning(
                "No active 'iPhone USB' network service found. "
                "Skipping automatic macOS system proxy configuration."
            )
            return False

        try:
            subprocess.run(
                [
                    "networksetup",
                    "-setwebproxy",
                    self.service_name,
                    self.host,
                    str(self.port),
                ],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    "networksetup",
                    "-setsecurewebproxy",
                    self.service_name,
                    self.host,
                    str(self.port),
                ],
                check=True,
                capture_output=True,
            )
            self._is_enabled = True
            self.logger.info(
                "System proxy ENABLED on '%s' -> %s:%s",
                self.service_name,
                self.host,
                self.port,
            )
            return True
        except subprocess.CalledProcessError as exc:
            self.logger.error("Failed to enable macOS proxy: %s", exc)
            return False

    def disable(self) -> None:
        """Disable HTTP and HTTPS proxies (idempotent)."""
        if not self.service_name or not self._is_enabled:
            return
        try:
            subprocess.run(
                [
                    "networksetup",
                    "-setwebproxystate",
                    self.service_name,
                    "off",
                ],
                capture_output=True,
                check=False,
            )
            subprocess.run(
                [
                    "networksetup",
                    "-setsecurewebproxystate",
                    self.service_name,
                    "off",
                ],
                capture_output=True,
                check=False,
            )
            self._is_enabled = False
            self.logger.info(
                "System proxy DISABLED on '%s'. Network restored.",
                self.service_name,
            )
        except Exception as exc:
            self.logger.error("Error restoring macOS proxy state: %s", exc)


class HttpToSocks5Bridge:
    """Asynchronous HTTP/HTTPS proxy forwarding requests over authenticated SOCKS5."""

    def __init__(self, config: BridgeConfig) -> None:
        """Initializes the bridge with the given configuration."""
        self.config = config
        self.logger = logging.getLogger("MacBridge")

    def check_environment(self) -> None:
        """Validate Python version and runtime platform."""
        if sys.version_info < (3, 8):
            raise RuntimeError("Python 3.8 or higher is required.")
        self.logger.info(
            "Runtime environment: Python %s on %s (%s)",
            platform.python_version(),
            platform.system(),
            platform.machine(),
        )

    async def preflight_check(self) -> bool:
        """Verify TCP reachability to the iPhone SOCKS5 server."""
        self.logger.info(
            "Running pre-flight check to iPhone at %s:%s...",
            self.config.iphone_ip,
            self.config.iphone_port,
        )
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(self.config.iphone_ip, self.config.iphone_port),
                timeout=3.0,
            )
            writer.close()
            await writer.wait_closed()
            self.logger.info(
                "Pre-flight check PASSED: iPhone SOCKS5 server is reachable."
            )
            return True
        except Exception as exc:
            self.logger.warning(
                "Pre-flight check WARNING: Cannot reach iPhone (%s). "
                "Ensure USB tethering is active and run_iphone.py is running.",
                exc,
            )
            return False

    @staticmethod
    async def _safe_close(writer: Optional[asyncio.StreamWriter]) -> None:
        """Safely closes a StreamWriter, ignoring transport errors."""
        if writer is None or writer.is_closing():
            return
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass

    @staticmethod
    def _optimize_socket(writer: asyncio.StreamWriter) -> None:
        """Enables TCP_NODELAY on the underlying socket to reduce latency."""
        sock = writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

    async def _pipe(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Relays data between two streams until EOF or connection error."""
        try:
            while True:
                data = await reader.read(BUFFER_SIZE)
                if not data:
                    break
                writer.write(data)
                await writer.drain()
        except (
            ConnectionResetError,
            BrokenPipeError,
            asyncio.CancelledError,
            OSError,
        ):
            pass
        finally:
            await self._safe_close(writer)

    async def connect_upstream_socks5(
        self, dst_host: str, dst_port: int
    ) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Establish an authenticated SOCKS5 tunnel to the target host."""
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.config.iphone_ip, self.config.iphone_port),
            timeout=UPSTREAM_TIMEOUT,
        )
        self._optimize_socket(writer)

        try:
            writer.write(b"\x05\x01\x02")
            await writer.drain()

            resp = await asyncio.wait_for(
                reader.readexactly(2), timeout=UPSTREAM_TIMEOUT
            )
            if resp != b"\x05\x02":
                raise ConnectionError(
                    "Upstream rejected SOCKS5 auth method: {!r}".format(resp)
                )

            u_bytes = self.config.username.encode("utf-8")
            p_bytes = self.config.password.encode("utf-8")
            if len(u_bytes) > 255 or len(p_bytes) > 255:
                raise ValueError("SOCKS5 username or password is too long")

            auth_pkt = (
                b"\x01"
                + bytes([len(u_bytes)])
                + u_bytes
                + bytes([len(p_bytes)])
                + p_bytes
            )
            writer.write(auth_pkt)
            await writer.drain()

            auth_resp = await asyncio.wait_for(
                reader.readexactly(2), timeout=UPSTREAM_TIMEOUT
            )
            if auth_resp != b"\x01\x00":
                raise PermissionError("Upstream SOCKS5 authentication failed.")

            host_bytes = dst_host.encode("utf-8")
            if len(host_bytes) > 255:
                raise ValueError("Domain name too long: {}".format(dst_host))

            req_pkt = (
                b"\x05\x01\x00\x03"
                + bytes([len(host_bytes)])
                + host_bytes
                + struct.pack("!H", dst_port)
            )
            writer.write(req_pkt)
            await writer.drain()

            rep = await asyncio.wait_for(
                reader.readexactly(4), timeout=UPSTREAM_TIMEOUT
            )
            if rep[0] != 0x05:
                raise ConnectionError("Invalid SOCKS5 reply.")
            if rep[1] != 0x00:
                raise ConnectionError(
                    "SOCKS5 CONNECT failed with reply code {}".format(rep[1])
                )

            atyp = rep[3]
            if atyp == 0x01:
                await reader.readexactly(6)
            elif atyp == 0x03:
                length = await reader.readexactly(1)
                await reader.readexactly(length[0] + 2)
            elif atyp == 0x04:
                await reader.readexactly(18)
            else:
                raise ConnectionError("Invalid SOCKS5 address type: {}".format(atyp))

            return reader, writer
        except Exception:
            await self._safe_close(writer)
            raise

    @staticmethod
    def parse_http_target(method: str, target: str) -> Tuple[str, int, str]:
        """Extract (host, port, relative_path) from an HTTP request target."""
        if method.upper() == "CONNECT":
            if ":" in target:
                host, port_str = target.rsplit(":", 1)
                return host, int(port_str), ""
            return target, 443, ""

        url_no_proto = target.split("://", 1)[-1]
        host_port, separator, path = url_no_proto.partition("/")
        relative_path = "/{}".format(path) if separator else "/"

        if ":" in host_port:
            host, port_str = host_port.rsplit(":", 1)
            return host, int(port_str), relative_path
        return host_port, 80, relative_path

    async def handle_client(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        """Handle an incoming local HTTP/HTTPS proxy request."""
        remote_writer: Optional[asyncio.StreamWriter] = None
        self._optimize_socket(client_writer)

        try:
            header_bytes = await asyncio.wait_for(
                client_reader.readuntil(b"\r\n\r\n"), timeout=UPSTREAM_TIMEOUT
            )
            if len(header_bytes) > MAX_HEADER_SIZE:
                client_writer.write(
                    b"HTTP/1.1 431 Request Header Fields Too Large\r\n\r\n"
                )
                await client_writer.drain()
                return

            lines = header_bytes.decode("utf-8", errors="replace").split("\r\n")
            if len(lines) < 2:
                return

            parts = lines[0].split(" ", 2)
            if len(parts) != 3:
                return

            method, target, version = parts
            host, port, relative_path = self.parse_http_target(method, target)
            self.logger.debug("%s %s:%s", method, host, port)

            try:
                remote_reader, remote_writer = await self.connect_upstream_socks5(
                    host, port
                )
            except Exception as exc:
                self.logger.debug(
                    "Upstream tunnel error for %s:%s: %s", host, port, exc
                )
                client_writer.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                await client_writer.drain()
                return

            if method.upper() == "CONNECT":
                client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await client_writer.drain()
            else:
                filtered: List[str] = [
                    "{} {} {}".format(method, relative_path, version)
                ]
                filtered.extend(
                    line
                    for line in lines[1:]
                    if line
                    and not line.lower().startswith(
                        ("proxy-connection:", "proxy-authorization:")
                    )
                )
                forward_payload = "\r\n".join(filtered).encode("utf-8")
                remote_writer.write(forward_payload)
                await remote_writer.drain()

            await asyncio.gather(
                self._pipe(client_reader, remote_writer),
                self._pipe(remote_reader, client_writer),
            )
        except (
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            asyncio.TimeoutError,
        ):
            pass
        except Exception as exc:
            self.logger.debug("Client session exception: %s", exc)
        finally:
            await self._safe_close(client_writer)
            await self._safe_close(remote_writer)

    async def start(self) -> None:
        """Start the local bridge server."""
        self.check_environment()
        await self.preflight_check()
        server = await asyncio.start_server(
            self.handle_client,
            self.config.local_host,
            self.config.local_port,
            limit=MAX_HEADER_SIZE,
        )
        self.logger.info(
            "Mac HTTP Bridge listening on %s:%s",
            self.config.local_host,
            self.config.local_port,
        )
        self.logger.info("Press Ctrl+C to stop and restore network settings.")
        async with server:
            await server.serve_forever()
