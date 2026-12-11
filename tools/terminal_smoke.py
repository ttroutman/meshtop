"""Exercise the actual curses keyboard loop with simulated traffic in an offline PTY."""
import fcntl
import os
from pathlib import Path
import pty
import select
import struct
import subprocess
import sys
import termios
import time


def expect(fd, marker):
    # Look for a changed heading, allowing curses to redraw only changed cells.
    end = time.monotonic() + 5
    output = bytearray()
    while marker not in output:
        remaining = end - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise AssertionError(f"Timed out waiting for {marker!r}")
        chunk = os.read(fd, 16384)
        if not chunk:
            raise AssertionError(f"Terminal closed before {marker!r}")
        output.extend(chunk)


def check(bundle, width, height):
    master, slave = pty.openpty()
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", height, width, 0, 0))
        env = dict(os.environ, TERM="xterm-256color")
        for key in ("LINES", "COLUMNS"):
            env.pop(key, None)
        proc = subprocess.Popen(
            [sys.executable, "-I", "-S", bundle, "--demo", "--view", "reach"],
            stdin=slave, stdout=slave, stderr=slave, env=env,
        )
        try:
            expect(master, b"STATION")
            for key, marker in (
                (b"\r", b"Sender"), (b"p\r", b"When"), (b"\r", b"RECORD"),
                (b"\x1b", b"When"), (b"\x1b", b"Sender"), (b"\x1b", b"STATION"),
                (b"h", b"OPERATOR GUIDE"),
            ):
                os.write(master, key)
                expect(master, marker)
            os.write(master, b"q")
            # Drain the rest of the guide and terminal cleanup before joining.
            # macOS PTYs can block the child after just one full screen.
            deadline = time.monotonic() + 5
            while proc.poll() is None and time.monotonic() < deadline:
                if select.select([master], [], [], 0.05)[0]:
                    os.read(master, 16384)
            if proc.wait(timeout=5):
                raise AssertionError(f"Unexpected exit {proc.returncode}")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    finally:
        os.close(slave)
        os.close(master)
    print(f"{width}x{height} keyboard navigation OK")


if __name__ == "__main__":
    archive = Path(__file__).resolve().parents[1] / "dist" / "meshtop.pyz"
    for size in ((66, 15), (80, 24), (140, 32)):
        check(archive, *size)
