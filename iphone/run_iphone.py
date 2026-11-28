#!/usr/bin/env python3
"""CLI Entrypoint for the iOS Local SOCKS5 Proxy Server."""

import argparse
import asyncio
import logging
import sys

from socks5_core import ServerConfig, Socks5Server


def parse_args() -> argparse.Namespace:
    """Parses command-line arguments."""
    parser = argparse.ArgumentParser(
        description="iOS Local SOCKS5 Proxy Server (Python 3.8+)"
    )
    parser.add_argument(
        "--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)"
    )
    parser.add_argument(
        "--port", type=int, default=1080, help="Bind port (default: 1080)"
    )
    parser.add_argument("--user", default="admin", help="SOCKS5 username")
    parser.add_argument("--password", default="password123", help="SOCKS5 password")
    parser.add_argument(
        "--no-monitor", action="store_true", help="Disable live status bar"
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Set logging verbosity",
    )
    return parser.parse_args()


def main() -> int:
    """Configures logging and runs the SOCKS5 server event loop."""
    args = parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logger = logging.getLogger("CLI")

    config = ServerConfig(
        host=args.host,
        port=args.port,
        username=args.user,
        password=args.password,
        enable_monitor=not args.no_monitor,
        log_level=args.log_level,
    )

    server = Socks5Server(config)
    try:
        asyncio.run(server.start())
    except KeyboardInterrupt:
        sys.stdout.write("\n")
        logger.info("SOCKS5 Server stopped cleanly by user.")
    except Exception as exc:
        logger.critical(f"Fatal server error: {exc}", exc_info=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
