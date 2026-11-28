#!/usr/bin/env python3
"""CLI Entrypoint for the macOS HTTP-to-SOCKS5 USB Bridge."""

import argparse
import asyncio
import atexit
import logging
import signal
import sys

from bridge_core import BridgeConfig, HttpToSocks5Bridge, MacSystemProxyManager


def parse_args() -> argparse.Namespace:
    """Parses command-line arguments."""
    parser = argparse.ArgumentParser(
        description="macOS HTTP-to-SOCKS5 USB Bridge (Python 3.8+)"
    )
    parser.add_argument(
        "--local-host",
        default="127.0.0.1",
        help="Local HTTP proxy bind address (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--local-port",
        type=int,
        default=8080,
        help="Local HTTP proxy bind port (default: 8080)",
    )
    parser.add_argument(
        "--iphone-ip",
        default="172.20.10.1",
        help="iPhone USB tethering gateway IP (default: 172.20.10.1)",
    )
    parser.add_argument(
        "--iphone-port",
        type=int,
        default=1080,
        help="iPhone SOCKS5 server port (default: 1080)",
    )
    parser.add_argument(
        "--user",
        default="admin",
        help="SOCKS5 authentication username (default: admin)",
    )
    parser.add_argument(
        "--password",
        default="password123",
        help="SOCKS5 authentication password (default: password123)",
    )
    parser.add_argument(
        "--service",
        default=None,
        help='Override macOS network service name (e.g. "iPhone USB")',
    )
    parser.add_argument(
        "--no-auto-proxy",
        action="store_true",
        help="Do not automatically modify macOS system proxy settings",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Set logging verbosity (default: INFO)",
    )
    return parser.parse_args()


def main() -> int:
    """Configures logging, registers crash-safe proxy hooks, and runs the bridge."""
    args = parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logger = logging.getLogger("CLI")

    config = BridgeConfig(
        local_host=args.local_host,
        local_port=args.local_port,
        iphone_ip=args.iphone_ip,
        iphone_port=args.iphone_port,
        username=args.user,
        password=args.password,
        service_name=args.service,
        auto_proxy=not args.no_auto_proxy,
        log_level=args.log_level,
    )

    proxy_mgr = MacSystemProxyManager(
        config.local_host, config.local_port, config.service_name
    )

    # Ensure macOS system proxy is always reverted on exit or termination signals
    atexit.register(proxy_mgr.disable)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda _s, _f: sys.exit(0))

    if config.auto_proxy:
        proxy_mgr.enable()

    bridge = HttpToSocks5Bridge(config)
    try:
        asyncio.run(bridge.start())
    except KeyboardInterrupt:
        logger.info("Bridge stopped cleanly by user.")
    except Exception as exc:
        logger.critical(f"Fatal bridge error: {exc}", exc_info=True)
        return 1
    finally:
        proxy_mgr.disable()
    return 0


if __name__ == "__main__":
    sys.exit(main())
