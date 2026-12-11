"""End-to-end evidence from the two public G3 observer feeds. No MQTT client."""
from __future__ import annotations

import http.client
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache


@dataclass(frozen=True)
class Broker:
    name: str
    server: str
    analyzer: str

    @property
    def source(self):
        return self.name.lower()


BROKERS = (
    Broker("MeshTexas", "mqtt.meshtexas.org:443", "analyzer.meshtexas.org"),
    Broker("Comchan", "obs.comchan.net:443", "analyzer.comchan.net"),
)
POLL = 60


@dataclass(frozen=True)
class Receipt:
    seen: float | None
    packet: float | None
    hourly: int | None


def _timestamp(value):
    if not isinstance(value, str) or len(value) > 48:
        return None
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is not None:
            ts = stamp.timestamp()
            if 0 < ts <= time.time() + 30:
                return ts
    except (ValueError, OSError, OverflowError):
        pass
    return None


def observe(broker: Broker, observer_id: str) -> Receipt:
    if not re.fullmatch("[0-9a-fA-F]{64}", observer_id) or broker not in BROKERS:
        raise ValueError("invalid observer settings")
    conn = http.client.HTTPSConnection(broker.analyzer, timeout=3)
    try:
        conn.request("GET", "/api/observers/" + observer_id.upper(),
                     headers={"Accept": "application/json", "User-Agent": "meshtop"})
        response = conn.getresponse()
        if response.status != 200:
            raise OSError("analyzer unavailable")
        body = response.read(262145)
    finally:
        conn.close()
    if len(body) > 262144:
        raise ValueError("oversize observer response")
    data = json.loads(body)
    if not isinstance(data, dict) or str(data.get("id")).upper() != observer_id.upper():
        raise ValueError("unexpected observer")
    seen = _timestamp(data.get("last_seen"))
    last = _timestamp(data.get("last_packet_at"))
    if seen is None and last is None:
        raise ValueError("no usable timestamps")
    n = data.get("packetsLastHour")
    return Receipt(seen, last, n if type(n) is int and 0 <= n < 2**53 else None)


@lru_cache(maxsize=1)
def local_usage(path, minute):
    """Cache one optional SQLite projection per completed minute in the helper."""
    import sqlite3
    try:
        from .mqtt_usage import read_usage
        return read_usage(path)
    except (sqlite3.Error, ValueError, OSError):
        return {}


def delivery(data, broker):
    """Label receipt freshness, not a TCP or authenticated session state."""
    source = broker.source
    status = data.health.get(source)
    if status is None:
        return "OFF"
    if status.issue:
        return "WAIT" if status.issue == "pending" else "UNKNOWN"
    if status.success is None or data.now - status.success >= 3 * POLL:
        return "UNKNOWN"
    item = data.mqtt.get(source)
    if not item:
        return "UNKNOWN"
    if item.packet is not None and data.now - item.packet <= 120:
        return "FRESH"
    if data.now - max(item.seen or 0, item.packet or 0) <= 600:
        return "QUIET"
    return "STALE"
