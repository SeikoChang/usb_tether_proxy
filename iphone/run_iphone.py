#!/usr/bin/env python3
"""CLI Entrypoint for the iOS Local SOCKS5 Proxy Server.

Includes an automatic background silent-audio keep-alive mechanism using
a-Shell's built-in `play` command so the server continues running when the
app is backgrounded or the iPhone screen is locked.

Compatibility: Python 3.8+
"""

import argparse
import asyncio
import atexit
import logging
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from typing import Optional
import wave

from socks5_core import ServerConfig, Socks5Server


class IosBackgroundKeepAlive:
    """Prevents iOS background suspension via silent WAV playback in a-Shell."""

    def __init__(self) -> None:
        self.logger = logging.getLogger("IosKeepAlive")
        self.logger.info("Initializing iOS background silent-audio keep-alive...")
        self.wav_path = os.path.join(tempfile.gettempdir(), "usb_proxy_keepalive.wav")
        self._proc: Optional[subprocess.Popen] = None

    def _create_silent_wav(self) -> None:
        """Generates a 1-second 8kHz 8-bit mono silent WAV file using stdlib."""
        self.logger.info(
            f"Generates a 1-second 8kHz 8-bit mono silent WAV file {self.wav_path} using stdlib, exit = {os.path.exists(self.wav_path)}"
        )
        if os.path.exists(self.wav_path):
            return
        self.logger.info(
            "Creating silent WAV file for background keep-alive: %s", self.wav_path
        )
        with wave.open(self.wav_path, "w") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(1)
            wf.setframerate(8000)
            # 0x80 represents zero amplitude (silence) in 8-bit unsigned PCM
            wf.writeframes(b"\x80" * 8000)

    def start(self) -> bool:
        """Starts looping the silent WAV file in the background."""
        self.logger.info(f"Starting iOS background silent-audio keep-alive..., system = {platform.system()}, which play = {shutil.which('play')}")
        if platform.system() != "iOS":
            return False

        if not shutil.which("play"):
            self.logger.warning(
                "a-Shell 'play' command not found. Background keep-alive skipped."
            )
            return False

        try:
            self.logger.info(
                "trying to create silent WAV file for background keep-alive (safe to lock screen or"
            )
            self._create_silent_wav()
            loop_cmd = f'while true; do play "{self.wav_path}"; done'
            self.logger.info("Starting background silent-audio keep-alive loop...")
            self._proc = subprocess.Popen(
                ["sh", "-c", loop_cmd],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.logger.info(
                "Background silent-audio keep-alive ENABLED (safe to lock screen or"
                " switch apps)."
            )
            return True
        except Exception as exc:
            self.logger.warning(f"Failed to start background keep-alive: {exc}")
            return False

    def stop(self) -> None:
        """Terminates the background audio loop cleanly."""
        if self._proc is None:
            return
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self.logger.info("Background keep-alive stopped.")
        self._proc = None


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
        "--no-keepalive",
        action="store_true",
        help="Disable background silent-audio keep-alive",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Set logging verbosity",
    )
    return parser.parse_args()


def main() -> int:
    """Configures logging, starts background keep-alive, and runs the server."""
    args = parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logger = logging.getLogger("CLI")

    logger.info(
        "Starting iOS Local SOCKS5 Proxy Server on %s:%s (User: '%s', Monitor: %s, Keep-Alive: %s)",
        args.host,
        args.port,
        args.user,
        not args.no_monitor,
        not args.no_keepalive,
    )

    keep_alive = IosBackgroundKeepAlive()
    atexit.register(keep_alive.stop)

    if not args.no_keepalive:
        logger.info("Starting background silent-audio keep-alive...")
        keep_alive.start()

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
    finally:
        keep_alive.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
