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
import sys
import tempfile
import wave
import ctypes
import ctypes.util

from socks5_core import ServerConfig, Socks5Server


class IosBackgroundKeepAlive:
    """Uses iOS native AVAudioSession & AVAudioPlayer via ctypes (ARM64 ABI safe)."""

    def __init__(self) -> None:
        self.logger = logging.getLogger("IosKeepAlive")
        self.wav_path = os.path.join(tempfile.gettempdir(), "usb_proxy_keepalive.wav")
        self._player: Optional[int] = None
        self._objc = None
        self._msg_send_addr: int = 0

    def _create_silent_wav(self) -> None:
        """Generates a 5-second 8kHz 8-bit mono silent WAV file."""
        if os.path.exists(self.wav_path):
            return
        with wave.open(self.wav_path, "w") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(1)
            wf.setframerate(8000)
            wf.writeframes(b"\x80" * 40000)

    def _call_objc(self, target: int, sel_name: bytes, *args, argtypes=()):
        """Invokes an Objective-C method safely on ARM64 without None restype issues."""
        sel = self._objc.sel_registerName(sel_name)
        # Always use c_void_p as restype to avoid CFUNCTYPE(None) quirks on iOS Python
        proto = ctypes.CFUNCTYPE(
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, *argtypes
        )
        func = proto(self._msg_send_addr)
        return func(target, sel, *args)

    def start(self) -> bool:
        """Configures AVAudioSession Playback category and starts hardware-looped AVAudioPlayer."""
        self.logger.info("Attempting to start native AVAudioPlayer keep-alive..., system=%s, machine=%s", platform.system(), platform.machine())
        if platform.system() != "iOS" or not platform.machine().startswith("iPhone"):
            self.logger.warning("Native AVAudioPlayer keep-alive is only supported on iOS ARM64.")
            return False

        try:
            self._create_silent_wav()

            ctypes.cdll.LoadLibrary(
                "/System/Library/Frameworks/AVFoundation.framework/AVFoundation"
            )
            objc_path = ctypes.util.find_library("objc") or "/usr/lib/libobjc.A.dylib"
            self._objc = ctypes.cdll.LoadLibrary(objc_path)

            self._objc.objc_getClass.restype = ctypes.c_void_p
            self._objc.objc_getClass.argtypes = [ctypes.c_char_p]
            self._objc.sel_registerName.restype = ctypes.c_void_p
            self._objc.sel_registerName.argtypes = [ctypes.c_char_p]

            # Resolve raw function pointer address of objc_msgSend
            self._msg_send_addr = ctypes.cast(
                self._objc.objc_msgSend, ctypes.c_void_p
            ).value

            # 1. Configure AVAudioSession sharedInstance -> Playback
            session_cls = self._objc.objc_getClass(b"AVAudioSession")
            session = self._call_objc(session_cls, b"sharedInstance")

            ns_str_cls = self._objc.objc_getClass(b"NSString")
            cat_str = self._call_objc(
                ns_str_cls,
                b"stringWithUTF8String:",
                b"AVAudioSessionCategoryPlayback",
                argtypes=(ctypes.c_char_p,),
            )
            self._call_objc(
                session,
                b"setCategory:error:",
                cat_str,
                None,
                argtypes=(ctypes.c_void_p, ctypes.c_void_p),
            )
            self._call_objc(
                session,
                b"setActive:error:",
                1,
                None,
                argtypes=(ctypes.c_int, ctypes.c_void_p),
            )

            # 2. Initialize AVAudioPlayer with NSURL
            path_ns = self._call_objc(
                ns_str_cls,
                b"stringWithUTF8String:",
                self.wav_path.encode("utf-8"),
                argtypes=(ctypes.c_char_p,),
            )
            url_cls = self._objc.objc_getClass(b"NSURL")
            file_url = self._call_objc(
                url_cls,
                b"fileURLWithPath:",
                path_ns,
                argtypes=(ctypes.c_void_p,),
            )

            player_cls = self._objc.objc_getClass(b"AVAudioPlayer")
            player_alloc = self._call_objc(player_cls, b"alloc")
            player = self._call_objc(
                player_alloc,
                b"initWithContentsOfURL:error:",
                file_url,
                None,
                argtypes=(ctypes.c_void_p, ctypes.c_void_p),
            )

            if not player:
                self.logger.warning("Failed to initialize native AVAudioPlayer.")
                return False

            # 3. Set infinite loop (-1) and start playback
            self._call_objc(
                player,
                b"setNumberOfLoops:",
                -1,
                argtypes=(ctypes.c_long,),
            )
            self._call_objc(player, b"prepareToPlay")
            started = self._call_objc(player, b"play")

            # Check lowest byte of return value (BOOL in Objective-C is 1-byte signed char)
            if started and (started & 0xFF):
                self._player = player
                self.logger.info(
                    "Native AVAudioPlayer keep-alive ACTIVE (check iOS Control Center)."
                )
                return True

            self.logger.warning(
                "AVAudioPlayer.play() returned False (audio focus blocked)."
            )
            return False

        except Exception as exc:
            self.logger.warning(f"Native AVAudioPlayer keep-alive failed: {exc}")
            return False

    def stop(self) -> None:
        """Stops the native AVAudioPlayer cleanly."""
        if self._player and self._msg_send_addr:
            try:
                self._call_objc(self._player, b"stop")
            except Exception:
                pass
            self._player = None
            self.logger.info("Native AVAudioPlayer keep-alive stopped.")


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
