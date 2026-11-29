"""iOS Local SOCKS5 Proxy Server Core Module (RFC 1928 & RFC 1929).

Provides an asynchronous, zero-dependency SOCKS5 server designed to relay
TCP connections over an iPhone's native cellular interface.

Compatibility: Python 3.8+
"""

import asyncio
from dataclasses import dataclass
import logging
import platform
import socket
import struct
import sys
from typing import Optional, Tuple

SOCKS_VERSION = 0x05
AUTH_METHOD_USER_PASS = 0x02
AUTH_METHOD_NO_ACCEPTABLE = 0xFF
USER_PASS_VERSION = 0x01
AUTH_SUCCESS = 0x00
AUTH_FAILURE = 0x01
CMD_CONNECT = 0x01
ATYP_IPV4 = 0x01
ATYP_DOMAIN = 0x03
ATYP_IPV6 = 0x04
REP_SUCCESS = 0x00
REP_GENERAL_FAILURE = 0x01
REP_CMD_NOT_SUPPORTED = 0x07
REP_ATYP_NOT_SUPPORTED = 0x08

BUFFER_SIZE = 65536
HANDSHAKE_TIMEOUT = 10.0
CONNECT_TIMEOUT = 15.0


class SingleLineStatusHandler(logging.StreamHandler):
    """Custom logging handler that renders metrics on a single overwriting line."""

    def emit(self, record: logging.LogRecord) -> None:
        """Formats and writes a log record, overwriting the line on a TTY."""
        try:
            msg = self.format(record)
            if self.stream.isatty():
                self.stream.write(f"\r\033[K{msg}")
            else:
                self.stream.write(f"{msg}\n")
            self.flush()
        except Exception:
            self.handleError(record)


@dataclass
class ServerConfig:
    """Configuration parameters for the SOCKS5 proxy server."""

    host: str = "0.0.0.0"
    port: int = 1080
    username: str = "admin"
    password: str = "password123"
    enable_monitor: bool = True
    log_level: str = "INFO"


# pylint: disable=too-few-public-methods
class TrafficStats:
    """Tracks active connections and cumulative byte throughput."""

    def __init__(self) -> None:
        """Initializes connection and byte throughput counters."""
        self.active_conns: int = 0
        self.total_conns: int = 0
        self.bytes_up: int = 0
        self.bytes_down: int = 0

    @staticmethod
    def format_bytes(size: float) -> str:
        """Formats raw byte counts into human-readable units."""
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if size < 1024.0:
                return f"{size:6.2f} {unit}"
            size /= 1024.0
        return f"{size:6.2f} PB"


class Socks5Server:
    """Asynchronous SOCKS5 Proxy Server supporting RFC 1929 authentication."""

    def __init__(self, config: ServerConfig) -> None:
        """Initializes the SOCKS5 server with configuration, stats, and loggers."""
        self.config = config
        self.stats = TrafficStats()
        self.logger = logging.getLogger("Socks5Server")
        self.monitor_logger = self._setup_monitor_logger()
        self._server: Optional[asyncio.AbstractServer] = None

    @staticmethod
    def _setup_monitor_logger() -> logging.Logger:
        """Configures a dedicated non-propagating logger for live throughput metrics."""
        mon_logger = logging.getLogger("Socks5Monitor")
        mon_logger.propagate = False
        if not mon_logger.handlers:
            handler = SingleLineStatusHandler(sys.stdout)
            handler.setFormatter(logging.Formatter("%(message)s"))
            mon_logger.addHandler(handler)
        mon_logger.setLevel(logging.INFO)
        return mon_logger

    def check_environment(self) -> None:
        """Validates Python version, OS platform, and port privileges."""
        if sys.version_info < (3, 8):
            raise RuntimeError("Python 3.8 or higher is required.")

        self.logger.info(
            f"Runtime environment: Python {platform.python_version()} "
            f"on {platform.system()} ({platform.machine()})"
        )
        if self.config.port < 1024:
            self.logger.warning(
                f"Port {self.config.port} is privileged (<1024). "
                "Non-jailbroken iOS sandboxes will reject binding to this port."
            )

    async def _pipe(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        direction: str,
    ) -> None:
        """Relays data asynchronously between two streams until EOF or error."""
        try:
            while True:
                data = await reader.read(BUFFER_SIZE)
                if not data:
                    break
                if direction == "up":
                    self.stats.bytes_up += len(data)
                else:
                    self.stats.bytes_down += len(data)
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

    @staticmethod
    async def _safe_close(writer: Optional[asyncio.StreamWriter]) -> None:
        """Safely closes a StreamWriter without raising transport exceptions."""
        if writer is None or writer.is_closing():
            return
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass

    @staticmethod
    def _optimize_socket(writer: asyncio.StreamWriter) -> None:
        """Disables Nagle's algorithm to reduce cellular latency."""
        sock = writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

    async def _authenticate(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> bool:
        """Performs SOCKS5 method negotiation and RFC 1929 credential verification."""
        header = await asyncio.wait_for(
            reader.readexactly(2), timeout=HANDSHAKE_TIMEOUT
        )
        ver, nmethods = struct.unpack("!BB", header)
        if ver != SOCKS_VERSION or nmethods == 0:
            return False

        methods = await asyncio.wait_for(
            reader.readexactly(nmethods), timeout=HANDSHAKE_TIMEOUT
        )
        if AUTH_METHOD_USER_PASS not in methods:
            writer.write(struct.pack("!BB", SOCKS_VERSION, AUTH_METHOD_NO_ACCEPTABLE))
            await writer.drain()
            return False

        writer.write(struct.pack("!BB", SOCKS_VERSION, AUTH_METHOD_USER_PASS))
        await writer.drain()

        auth_ver = await asyncio.wait_for(
            reader.readexactly(1), timeout=HANDSHAKE_TIMEOUT
        )
        if auth_ver[0] != USER_PASS_VERSION:
            return False

        ulen = await asyncio.wait_for(reader.readexactly(1), timeout=HANDSHAKE_TIMEOUT)
        uname = (
            await asyncio.wait_for(
                reader.readexactly(ulen[0]), timeout=HANDSHAKE_TIMEOUT
            )
        ).decode("utf-8", errors="replace")

        plen = await asyncio.wait_for(reader.readexactly(1), timeout=HANDSHAKE_TIMEOUT)
        passwd = (
            await asyncio.wait_for(
                reader.readexactly(plen[0]), timeout=HANDSHAKE_TIMEOUT
            )
        ).decode("utf-8", errors="replace")

        if uname == self.config.username and passwd == self.config.password:
            writer.write(struct.pack("!BB", USER_PASS_VERSION, AUTH_SUCCESS))
            await writer.drain()
            return True

        writer.write(struct.pack("!BB", USER_PASS_VERSION, AUTH_FAILURE))
        await writer.drain()
        return False

    async def _parse_target(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> Optional[Tuple[str, int]]:
        """Parses the SOCKS5 destination address and port."""
        req = await asyncio.wait_for(reader.readexactly(4), timeout=HANDSHAKE_TIMEOUT)
        ver, cmd, _, atyp = struct.unpack("!BBBB", req)

        if ver != SOCKS_VERSION:
            return None

        if cmd != CMD_CONNECT:
            writer.write(
                b"\x05"
                + bytes([REP_CMD_NOT_SUPPORTED])
                + b"\x00\x01\x00\x00\x00\x00\x00\x00"
            )
            await writer.drain()
            return None

        if atyp == ATYP_IPV4:
            raw_ip = await asyncio.wait_for(
                reader.readexactly(4), timeout=HANDSHAKE_TIMEOUT
            )
            dst_addr = socket.inet_ntoa(raw_ip)
        elif atyp == ATYP_DOMAIN:
            domain_len = await asyncio.wait_for(
                reader.readexactly(1), timeout=HANDSHAKE_TIMEOUT
            )
            raw_domain = await asyncio.wait_for(
                reader.readexactly(domain_len[0]), timeout=HANDSHAKE_TIMEOUT
            )
            dst_addr = raw_domain.decode("utf-8", errors="strict")
        elif atyp == ATYP_IPV6:
            raw_ip6 = await asyncio.wait_for(
                reader.readexactly(16), timeout=HANDSHAKE_TIMEOUT
            )
            dst_addr = socket.inet_ntop(socket.AF_INET6, raw_ip6)
        else:
            writer.write(
                b"\x05"
                + bytes([REP_ATYP_NOT_SUPPORTED])
                + b"\x00\x01\x00\x00\x00\x00\x00\x00"
            )
            await writer.drain()
            return None

        raw_port = await asyncio.wait_for(
            reader.readexactly(2), timeout=HANDSHAKE_TIMEOUT
        )
        dst_port = struct.unpack("!H", raw_port)[0]
        return dst_addr, dst_port

    async def handle_client(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        """Lifecycle handler for each incoming client connection."""
        self.stats.active_conns += 1
        self.stats.total_conns += 1
        peer = client_writer.get_extra_info("peername")
        remote_writer: Optional[asyncio.StreamWriter] = None

        self._optimize_socket(client_writer)

        try:
            if not await self._authenticate(client_reader, client_writer):
                self.logger.warning(f"Authentication rejected from {peer}")
                return

            target = await self._parse_target(client_reader, client_writer)
            if not target:
                return

            dst_addr, dst_port = target
            self.logger.debug(f"Tunneling {peer} -> {dst_addr}:{dst_port}")

            try:
                remote_reader, remote_writer = await asyncio.wait_for(
                    asyncio.open_connection(dst_addr, dst_port), timeout=CONNECT_TIMEOUT
                )
            except Exception as exc:
                self.logger.debug(f"Upstream error for {dst_addr}:{dst_port}: {exc}")
                client_writer.write(
                    b"\x05"
                    + bytes([REP_GENERAL_FAILURE])
                    + b"\x00\x01\x00\x00\x00\x00\x00\x00"
                )
                await client_writer.drain()
                return

            self._optimize_socket(remote_writer)
            client_writer.write(
                b"\x05" + bytes([REP_SUCCESS]) + b"\x00\x01\x00\x00\x00\x00\x00\x00"
            )
            await client_writer.drain()

            await asyncio.gather(
                self._pipe(client_reader, remote_writer, "up"),
                self._pipe(remote_reader, client_writer, "down"),
            )

        except (asyncio.IncompleteReadError, asyncio.TimeoutError, UnicodeError):
            pass
        except Exception as exc:
            self.logger.debug("Session exception (%s): %s", peer, exc)
        finally:
            self.stats.active_conns -= 1
            await self._safe_close(client_writer)
            await self._safe_close(remote_writer)

    async def _monitor_loop(self) -> None:
        """Emit real-time bandwidth throughput via SingleLineStatusHandler."""
        last_up = 0
        last_down = 0
        while True:
            await asyncio.sleep(1.0)
            curr_up = self.stats.bytes_up
            curr_down = self.stats.bytes_down
            speed_up = curr_up - last_up
            speed_down = curr_down - last_down
            last_up = curr_up
            last_down = curr_down
            self.monitor_logger.info(
                "[Active: %2d | Total: %4d] ↓ %s/s | ↑ %s/s | Sum: %s",
                self.stats.active_conns,
                self.stats.total_conns,
                TrafficStats.format_bytes(speed_down),
                TrafficStats.format_bytes(speed_up),
                TrafficStats.format_bytes(curr_down + curr_up),
            )

    async def start(self) -> None:
        """Start the SOCKS5 server and optional throughput monitor."""
        self.check_environment()
        self._server = await asyncio.start_server(
            self.handle_client,
            self.config.host,
            self.config.port,
            reuse_address=True,
        )
        self.logger.info(
            "SOCKS5 Server listening on %s:%s (User: '%s')",
            self.config.host,
            self.config.port,
            self.config.username,
        )
        tasks = [self._server.serve_forever()]
        if self.config.enable_monitor and self.config.log_level != "DEBUG":
            tasks.append(self._monitor_loop())
        async with self._server:
            await asyncio.gather(*tasks)
