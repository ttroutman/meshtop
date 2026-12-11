"""Two fixed metadata reads on a local socket. Each client has its own archive cursor."""
import json
import socket
import time
from dataclasses import asdict

from .models import Node, Packet
from .mqtt import local_usage

LIMIT = 4 * 1024 * 1024
SOCKET = "/run/meshtop.sock"
LEGACY_SOCKET = "/run/mesh-tui.sock"


def project(op, stats, archive):
    if op == b"stats\n":
        values, _, _ = stats.read()
        return {"stats": values | local_usage(archive.path, int(time.time() // 60))}
    if op == b"archive\n":
        packets, nodes, warning = archive.read()
        return {"packets": [asdict(p) for p in packets],
                "nodes": [asdict(n) for n in nodes], "warning": warning}
    raise ValueError("unsupported operation")


def serve(reader, writer, stats, archive):
    while op := reader.readline(16):
        if op not in (b"stats\n", b"archive\n"):
            break
        try:
            result = project(op, stats, archive)
            reply = json.dumps(result, allow_nan=False, separators=(",", ":")).encode()
        except Exception as exc:
            # Send only a fixed error category. No database paths or HTTP bodies.
            from .monitor import failure
            reply = json.dumps({"error": failure(exc)}).encode()
        if len(reply) >= LIMIT:
            reply = b'{"error":"oversize"}'
        writer.write(reply + b"\n")
        writer.flush()


class Reader:
    def __init__(self, source):
        self.source = source
        self.stream = None

    def read(self):
        if self.stream is None:
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(5)
                try:
                    sock.connect(SOCKET)
                except FileNotFoundError:
                    # Existing G3 installations can keep the original read-only helper.
                    sock.connect(LEGACY_SOCKET)
                self.stream = sock.makefile("rwb")
        try:
            self.stream.write(self.source.encode() + b"\n")
            self.stream.flush()
            line = self.stream.readline(LIMIT)
            if not line.endswith(b"\n"):
                raise OSError("bad helper reply")
            result = json.loads(line)
        except Exception:
            self.stream.close()
            self.stream = None
            raise
        if "error" in result:
            raise OSError(result["error"])
        if self.source == "stats":
            return result["stats"], [], []
        packets = []
        for row in result["packets"]:
            if row["path"] is not None:
                row["path"] = tuple(row["path"])
            packets.append(Packet(**row))
        return packets, [Node(**n) for n in result["nodes"]], result["warning"]
