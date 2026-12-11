"""Read the G3 GUI's saved v1 channel history without opening a radio client."""

import hashlib
import heapq
import json
import os
import re
import stat
import time
from datetime import datetime
from pathlib import Path

from .models import Message


MAX_BYTES = 8 * 1024 * 1024
MAX_MESSAGES = 250
DEVICE = "/run/g3-companion/serial"
HASHTAG = re.compile(r"#[a-zA-Z0-9_-]{1,31}")
HOP = re.compile(r"(?:[0-9A-Fa-f]{2}){1,3}")


def _plain(value: str) -> str:
    """Keep only printable text, removing terminal controls and bidi overrides."""
    return "".join(c if c.isprintable() else " " for c in value).strip()


def _relay_evidence(row: dict) -> tuple[int | None, tuple[str, ...] | None, str]:
    """Report the saved incoming path. GUI fallback events default to zero."""
    raw, size = row.get("path_hashes"), row.get("path_len")
    if size is not None and (type(size) is not int or not 0 <= size <= 63):
        return None, None, "invalid"
    if raw is None or raw == []:
        return (size, None, "reported") if size else (None, None, "unknown")
    if not isinstance(raw, list) or len(raw) > 63 or not all(
        isinstance(h, str) and HOP.fullmatch(h) and len(h) == len(raw[0]) for h in raw
    ):
        return None, None, "invalid"
    if size and size != len(raw):
        return None, None, "conflict"
    return len(raw), tuple(h.upper() for h in raw), "path"


def _project(row: object, allowed: frozenset[str]) -> Message | None:
    if not isinstance(row, dict) or row.get("direction") != "in":
        return None
    slot, name = row.get("channel"), row.get("channel_name")
    # The GUI uses None for DMs. Never rely on the name alone or on a
    # sender_pubkey being absent, since it may also resolve a group sender.
    if type(slot) is not int or not 0 <= slot < 40:
        return None
    if not isinstance(name, str) or name not in allowed:
        return None
    if not (name == "Public" if slot == 0 else HASHTAG.fullmatch(name)):
        return None
    sender, text, stamp = row.get("sender"), row.get("text"), row.get("timestamp_utc")
    if not isinstance(text, str) or not isinstance(stamp, str):
        return None
    try:
        date = datetime.fromisoformat(stamp)
        if date.tzinfo is None:
            return None
        ts = date.timestamp()
    except (ValueError, OverflowError, OSError):
        return None
    sender = _plain(sender[:80]) if isinstance(sender, str) else ""
    text = _plain(text[:512])
    if not text:
        return None
    # UI identity only. A short on-air hash alone could merge distinct posts.
    fields = json.dumps([ts, slot, name, sender, text]).encode()
    key = hashlib.blake2s(fields, digest_size=16).hexdigest()
    hops, path, evidence = _relay_evidence(row)
    snr = row.get("snr")
    if type(snr) not in (int, float) or not -64 <= snr <= 64 or snr == 0:
        snr = None
    return Message(key, ts, name, sender, text, hops, path, snr, evidence)


class Channels:
    """Cache only the allowed projection. Changes appear when the GUI flushes."""

    def __init__(self, path: Path, channels: tuple[str, ...]):
        self.path = path.expanduser()
        self._allowed = frozenset(channels)
        self._stamp = None
        self._retry_at = float("inf")
        self._messages: list[Message] = []

    @property
    def saved_at(self) -> float | None:
        """Modification time of the last successfully parsed GUI archive."""
        return None if self._stamp is None else self._stamp[-1] / 1e9

    def sample(self):
        """Compare GUI write ages to polling health without reading the RX log."""
        messages = self.read()
        raw_time = None
        if self.path.name.endswith("_messages.json"):
            raw = self.path.with_name(self.path.name.removesuffix("_messages.json") + "_rxlog.jsonl")
            try:
                info = raw.lstat()
                if stat.S_ISREG(info.st_mode):
                    raw_time = info.st_mtime
            except OSError:
                pass
        return messages, self.saved_at, raw_time

    def read(self) -> list[Message]:
        if not self._allowed:
            return []
        cutoff = time.time() + 30
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
        with os.fdopen(os.open(self.path, flags), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                raise ValueError("Expected a GUI archive of at most 8 MiB")
            stamp = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
            if (stamp == self._stamp and cutoff < self._retry_at
                    and (not self._messages or self._messages[-1].ts <= cutoff)):
                return self._messages.copy()
            data = stream.read(MAX_BYTES + 1)
            if len(data) != info.st_size:
                raise ValueError("GUI archive changed while reading")
        try:
            archive = json.loads(data)
        except (ValueError, RecursionError):
            raise ValueError("Unreadable GUI archive") from None
        if (
            not isinstance(archive, dict)
            or type(archive.get("version")) is not int
            or archive["version"] != 1
            or archive.get("address") != DEVICE
            or not isinstance(archive.get("messages"), list)
        ):
            raise ValueError("Expected a G3 GUI v1 message archive")
        # Track IDs only for the retained rows. An evicted post and its copies
        # have the same timestamp, so neither can displace a newer post.
        recent = []
        ids = set()
        retry_at = float("inf")
        for row in archive["messages"]:
            msg = _project(row, self._allowed)
            if msg is None or msg.id in ids:
                continue
            if msg.ts > cutoff:
                retry_at = min(retry_at, msg.ts)
                continue
            item = (msg.ts, msg.id, msg)
            if len(recent) == MAX_MESSAGES:
                if item <= recent[0]:
                    continue
                ids.remove(heapq.heappop(recent)[1])
            heapq.heappush(recent, item)
            ids.add(msg.id)
        self._messages = [item[2] for item in sorted(recent)]
        self._retry_at = retry_at
        self._stamp = stamp
        return self._messages.copy()
