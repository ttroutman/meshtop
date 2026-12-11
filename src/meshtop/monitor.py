"""Merge independent, bounded sources on the UI thread."""
from __future__ import annotations

import re
import sqlite3
import time
from functools import partial
from dataclasses import dataclass, field, replace
from queue import Queue, Empty
from threading import Event, Thread
from typing import Callable

from .config import Config
from .models import Message, Node, Packet
from .mqtt import BROKERS, POLL, Receipt, observe
from .reach import Reach, read_reach

INTERVAL = {"host": 2, "archive": 2, "stats": 5, "channels": 5,
            **{b.source: POLL for b in BROKERS},
            **{"reach_" + b.source: 600 for b in BROKERS}}
HISTORY = 900
CAPACITY = 2000


@dataclass(frozen=True)
class Status:
    success: float | None = None
    issue: str = "pending"

    def label(self, source: str, now: float) -> str:
        if self.success is None:
            return self.issue
        age = max(0, int(now - self.success))
        if self.issue:
            return f"{self.issue} / last OK {age}s ago"
        return f"{'STALE' if age >= INTERVAL[source] * 3 else 'OK'} {age}s"


@dataclass(frozen=True)
class Snapshot:
    now: float
    health: dict[str, Status] = field(default_factory=dict)
    host: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)
    rates: dict = field(default_factory=dict)
    packets: tuple[Packet, ...] = ()
    nodes: tuple[Node, ...] = ()
    messages: tuple[Message, ...] = ()
    source: str = "none"
    warning: str = ""
    mqtt: dict[str, Receipt] = field(default_factory=dict)
    reach: dict[str, Reach] = field(default_factory=dict)
    saved_at: float | None = None
    gui_rx_at: float | None = None

    @property
    def gui_lag(self):
        # A quiet inbox by itself is not evidence of a broken GUI connection.
        return (self.gui_rx_at is not None and self.now - self.gui_rx_at >= 300
                and any(0 <= self.now - p.ts <= 120 for p in self.packets))


def rates(before: dict, after: dict, elapsed: float) -> dict:
    """Recent station rates per minute, independent of packet window."""
    if not 0 < elapsed <= INTERVAL["stats"] * 3:
        return {}
    if after.get("uptime_seconds", 0) < before.get("uptime_seconds", 0):
        return {}
    delta = {key: after[key] - before[key] for key in before.keys() & after.keys()
             if key.endswith(("_count", "_sum_us", "_airtime_ms"))}
    if any(n < 0 for n in delta.values()):
        return {}
    result = {k: v * 60 / elapsed for k, v in delta.items() if k.endswith("_count")}
    for name, key in (("tx", "total_airtime_ms"), ("rx", "total_rx_airtime_ms")):
        if key in delta:
            result[f"{name}_airtime_pct"] = delta[key] / (elapsed * 10)
    count = delta.get("forward_latency_count")
    epoch = after.get("forward_latency_epoch")
    if (epoch and epoch == before.get("forward_latency_epoch") and count
            and "forward_latency_sum_us" in delta):
        result["forward_latency_ms"] = delta["forward_latency_sum_us"] / count / 1000
    return result


class Monitor:
    def __init__(self, sources: list[str]):
        self.health = {k: Status() for k in sources}
        self.host = {}
        self.mqtt = {}
        self.reach = {}
        self.saved_at = self.gui_rx_at = None
        self.stats = {}
        self.last_stats_clock = None
        self.rates = {}
        self.history = {"stats": {}, "archive": {}}
        self.nodes = {"stats": [], "archive": []}
        self.messages = ()
        self.warning = ""
        self.truncated = {}

    def update(self, source: str, value, issue: str, now: float, clock: float):
        if issue:
            self.health[source] = replace(self.health[source], issue=issue)
            if source == "channels":
                self.messages = ()
                self.saved_at = self.gui_rx_at = None
            return
        self.health[source] = Status(now, "")
        if source.startswith("reach_"):
            self.reach[source[6:]] = value
            return
        if source in {b.source for b in BROKERS}:
            self.mqtt[source] = value
            return
        if source == "host":
            self.host = value
            return
        if source == "channels":
            if isinstance(value, tuple):
                value, self.saved_at, self.gui_rx_at = value
            self.messages = tuple(value)
            return
        if source == "archive":
            packets, nodes, warning = value
            if warning:
                self.warning = warning
                if warning == "archive reset":
                    self.history[source].clear()
                self.truncated[source] = now + HISTORY
            elif self.truncated.get(source, 0) <= now:
                self.warning = ""
        else:
            stats, nodes, packets = value
            if self.last_stats_clock is not None:
                self.rates = rates(self.stats, stats, clock - self.last_stats_clock)
            self.stats, self.last_stats_clock = stats, clock
        self.nodes[source] = nodes
        seen = self.history[source]
        seen.update((p.id, p) for p in packets if now - HISTORY <= p.ts <= now + 2)
        records = sorted((p for p in seen.values() if p.ts >= now - HISTORY),
                         key=lambda p: p.ts, reverse=True)
        if len(records) > CAPACITY:
            self.truncated[source] = records[CAPACITY].ts + HISTORY
        self.history[source] = {p.id: p for p in records[:CAPACITY]}

    def snapshot(self, now: float) -> Snapshot:
        def good(name):
            status = self.health.get(name)
            return status and not status.issue and now - status.success < INTERVAL[name] * 3

        # Never add the two feeds. They can record the very same receptions.
        if good("archive"):
            source = "archive"
        elif good("stats") and self.history["stats"]:
            source = "stats"
        elif self.history["archive"]:
            source = "archive"
        elif self.history["stats"]:
            source = "stats"
        else:
            source = "none"
        packets = tuple(p for p in self.history.get(source, {}).values()
                        if now - HISTORY <= p.ts <= now)
        notes = []
        if source == "stats":
            notes.append("recent stats ring / partial")
        if source != "none" and not good(source):
            notes.append("STALE")
        if self.truncated.get(source, 0) > now:
            notes.append(self.warning if source == "archive" and self.warning else "history capped")
        # Preserve one inventory per snapshot. Keys may have different display widths.
        nodes = self.nodes["archive"] if good("archive") and self.nodes["archive"] else (
            self.nodes["stats"] or self.nodes["archive"]
        )
        return Snapshot(now, self.health.copy(), self.host, self.stats,
                        self.rates if good("stats") else {}, packets, tuple(nodes),
                        self.messages, source, " / ".join(notes), self.mqtt.copy(),
                        self.reach.copy(), self.saved_at, self.gui_rx_at)


def sources(config: Config) -> dict[str, Callable]:
    from .channels import Channels
    from .host import Host
    from .radio import Archive, Stats

    readers = {}
    if config.host:
        readers["host"] = Host().read
    if config.stats == "helper":
        from .helper import Reader
        readers["archive"] = Reader("archive").read
        readers["stats"] = Reader("stats").read
    else:
        if config.archive:
            readers["archive"] = Archive(config.archive).read
        if config.stats != "off":
            readers["stats"] = Stats(config.port, config.token_file, config.stats == "pilot").read
    if config.channels:
        readers["channels"] = Channels(config.messages, config.channels).sample
    if config.mqtt_observer_id:
        for broker in BROKERS:
            readers[broker.source] = partial(observe, broker, config.mqtt_observer_id)
            readers["reach_" + broker.source] = partial(read_reach, broker, config.mqtt_observer_id)
    return readers


def failure(exc: Exception) -> str:
    # Never expose response bodies, archive content, tokens or filenames.
    if isinstance(exc, FileNotFoundError):
        return "file missing"
    if isinstance(exc, PermissionError):
        return "permission denied"
    if isinstance(exc, ConnectionRefusedError):
        return "connection refused"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, sqlite3.Error):
        return "database unavailable"
    if isinstance(exc, ValueError):
        return "invalid data or settings"
    if isinstance(exc, OSError) and re.fullmatch(r"stats HTTP [0-9]{3}", str(exc)):
        return str(exc)
    return "unavailable"


class Live:
    """One waiting thread per source. No reader blocks keyboard or other readers."""

    def __init__(self, config: Config):
        self.readers = sources(config)
        self.monitor = Monitor(list(self.readers))
        self.stop = Event()
        self.queue = Queue(maxsize=16)

    def worker(self, name, read):
        while not self.stop.is_set():
            try:
                result, issue = read(), ""
            except Exception as exc:
                result, issue = None, failure(exc)
            self.queue.put((name, result, issue, time.time(), time.monotonic()))
            self.stop.wait(INTERVAL[name])

    def __enter__(self):
        for name, read in self.readers.items():
            Thread(target=self.worker, args=(name, read), daemon=True).start()
        return self

    def __exit__(self, *_):
        self.stop.set()

    def sample(self, wait=False):
        end = time.monotonic() + (6 if wait else 0)
        while True:
            pending = any(h.issue == "pending" for h in self.monitor.health.values())
            try:
                event = self.queue.get(timeout=max(0, end - time.monotonic()) if pending else 0)
            except Empty:
                break
            self.monitor.update(*event)
        return self.monitor.snapshot(time.time())
