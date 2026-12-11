"""Read-only projections of openHop counters, reception metadata and advertised nodes."""

from __future__ import annotations

import http.client
import json
import re
import sqlite3
import stat
import time
from collections import Counter
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from .models import Node, Packet

# https://github.com/meshcore-dev/MeshCore/blob/main/src/Packet.h
_KINDS = {
    0: "Request", 1: "Response", 2: "Text", 3: "ACK", 4: "Advert", 5: "Channel",
    6: "Group data", 7: "Anon request", 8: "Path", 9: "Trace", 10: "Multipart",
    11: "Control", 15: "Custom",
}
_ROLES = {
    "chat_node": "Companion", "client": "Companion", "chat": "Companion",
    "companion": "Companion", "room": "Room", "room_server": "Room",
    "sensor": "Sensor", "repeater": "Repeater",
}
_COUNTERS = (
    "rx_count", "forwarded_count", "dropped_count", "recv_flood_count",
    "recv_direct_count", "sent_flood_count", "sent_direct_count", "flood_dup_count",
    "direct_dup_count", "crc_error_count", "total_airtime_ms", "total_rx_airtime_ms",
    "router_queue_depth", "uptime_seconds", "duplicate_cache_size",
)
_MAX_RESPONSE = 2 * 1024 * 1024
_NODE_LIMIT = 512


def _number(x, low=0, high=2**53):
    return type(x) in (float, int) and low <= x <= high


def _flag(value) -> bool | None:
    if type(value) in (bool, int) and value in (0, 1):
        return bool(value)
    return None


def _rssi(value):
    return value if _number(value, -220, 0) and value < 0 else None


def _snr(value):
    # On the G3 a missing reading can be serialized as zero.
    return value if _number(value, -64, 64) and value != 0 else None


def _nodes(records, now) -> list[Node]:
    """Keep advertised roles separate from RF proofs, identities and authenticated sessions."""
    latest = {}
    for key, item in records:
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-fA-F]{16}(?:[0-9a-fA-F]{48})?", key):
            continue
        key = key.upper()
        ts = item.get("last_seen")
        if _number(ts, 1, now) and (key not in latest or latest[key]["last_seen"] < ts):
            latest[key] = item

    prefixes = Counter(key[:8] for key in latest)
    sequence = Counter()
    nodes = []
    for key, item in sorted(latest.items()):
        contact = str(item.get("contact_type", "")).strip().lower().replace(" ", "_")
        role = "Repeater" if _flag(item.get("is_repeater")) else _ROLES.get(contact, "Unknown")
        raw = item.get("node_name")
        name = "".join(c for c in raw if c.isprintable())[:40].strip() if isinstance(raw, str) else ""
        # Route 2 can also be a discovery import. zero_hop is sticky, and the
        # retained signal values need not describe the most recent advert.
        evidence = "Learned"
        if item.get("route_type") in (0, 1, 3) and len(key) == 64:
            evidence = "Zero-hop history" if _flag(item.get("zero_hop")) else "RF advert"
        short = key[:8]
        if prefixes[short] > 1:
            sequence[short] += 1
            short = f"{short}~{sequence[short]}"
        nodes.append(Node(short, name or short, role, item["last_seen"], evidence,
                          _rssi(item.get("rssi")), _snr(item.get("snr"))))
    return sorted(nodes, key=lambda n: n.ts, reverse=True)[:_NODE_LIMIT]


def _path(item) -> tuple[str, ...] | None:
    raw = item.get("original_path")
    if isinstance(raw, str) and len(raw) <= 1024:
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            return None
    if isinstance(raw, list) and 0 < len(raw) <= 63:
        if all(isinstance(s, str) and re.fullmatch(r"(?:[a-fA-F0-9]{2}){1,3}", s)
               and len(s) == len(raw[0]) for s in raw):
            return tuple(s.upper() for s in raw)
    # Missing/empty path metadata alone never establishes zero hops. Verify
    # the wire header for plain, unforwarded flood adverts only.
    header = item.get("header_prefix")
    if (raw is None and item.get("type") == 4 and item.get("route") == 1
            and _flag(item.get("transmitted")) is False and isinstance(header, str)
            and re.fullmatch(r"11(?:00|40|80)", header)):
        return ()
    return None


def _packet(item, now, ident) -> Packet | None:
    ts = item.get("timestamp")
    rssi = _rssi(item.get("rssi"))
    radio = item.get("rx_radio_id")
    if not _number(ts, now - 900, now) or (rssi is None and not (isinstance(radio, str) and radio)):
        return None
    kind, route = item.get("type"), item.get("route")
    name = _KINDS.get(kind, f"Type {kind}") if type(kind) is int and 0 <= kind <= 15 else "Unknown"
    mode = "Unknown"
    if type(route) is int:
        if route in (0, 1):
            mode = "Flood"
        elif route in (2, 3):
            mode = "Directed"
    # Directed paths describe instructions, and TRACE paths carry measurements.
    path = _path(item) if mode == "Flood" and kind != 9 else None
    return Packet(ident, ts, name, mode, rssi, _snr(item.get("snr")),
                  _flag(item.get("is_duplicate")), path,
                  transmitted=_flag(item.get("transmitted")))


def _gauges(data) -> dict:
    values = {k: data[k] for k in _COUNTERS if _number(data.get(k))}
    if _rssi(data.get("noise_floor_dbm")) is not None:
        values["noise_floor_dbm"] = data["noise_floor_dbm"]
    if data.get("radio_status") in ("ok", "error", "offline", "disconnected", "unknown"):
        values["radio_status"] = data["radio_status"]
    if type(data.get("modem_disconnected")) is bool:
        values["modem_disconnected"] = data["modem_disconnected"]
    hist = data.get("forward_latency_histogram")
    if (isinstance(hist, dict) and type(hist.get("epoch")) is int
            and 0 < hist["epoch"] < 2**63 and _number(hist.get("count"))
            and _number(hist.get("sum_us")) and hist["count"] == data.get("forward_latency_count")
            and hist["sum_us"] == data.get("forward_latency_sum_us")):
        for key in ("epoch", "count", "sum_us"):
            values["forward_latency_" + key] = hist[key]
    config = data.get("config")
    if isinstance(config, dict):
        radio, repeater = config.get("radio"), config.get("repeater")
        if config.get("radio_type") in ("sx1262", "sx126x", "modem_usb", "modem_tcp", "null"):
            values["radio_type"] = config["radio_type"]
        if isinstance(radio, dict):
            for key in ("frequency", "bandwidth", "spreading_factor", "coding_rate",
                        "tx_power", "preamble_length"):
                if _number(radio.get(key), -100 if key == "tx_power" else 0):
                    values[key] = radio[key]
        if isinstance(repeater, dict):
            if repeater.get("mode") in ("forward", "no_tx", "listen", "off"):
                values["repeater_mode"] = repeater["mode"]
            for key in ("max_flood_hops", "send_advert_interval_hours", "direct_advert_interval_hours"):
                if _number(repeater.get(key)):
                    values[key] = repeater[key]
    return values


class Stats:
    """GET only. The short /api/stats packet ring can fill gaps when no archive exists."""

    def __init__(self, port: int, token_file: Path | None, pilot: bool):
        self.port, self.token_file, self.pilot = port, token_file, pilot
        self._seen = {}
        self._next = -1

    def _fetch(self):
        if self.pilot and self.token_file is None:
            raise PermissionError("pilot stats requires a token")
        path = "/api/companion/pilot_stats" if self.pilot else "/api/stats"
        headers = {}
        if self.token_file is not None:
            mode = self.token_file.stat().st_mode
            if not stat.S_ISREG(mode) or mode & 0o007:
                raise PermissionError("stats token must be a private regular file")
            with self.token_file.open("rb") as f:
                raw = f.read(4097)
            token = raw.strip()
            if len(raw) > 4096 or not token or any(c < 33 or c > 126 for c in token):
                raise ValueError("invalid stats token")
            headers = ({"X-API-Key": token} if self.pilot else {"Authorization": b"Bearer " + token})
        # No redirects, proxies or caller-controlled path. Never include the
        # HTTP reason phrase, response body or authentication header in errors.
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            if response.status != 200:
                raise OSError(f"stats HTTP {response.status}")
            body = response.read(_MAX_RESPONSE + 1)
        except http.client.HTTPException:
            raise OSError("stats HTTP failure") from None
        finally:
            conn.close()
        if len(body) > _MAX_RESPONSE:
            raise ValueError("stats response too large")
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            raise ValueError("invalid stats response") from None
        if not isinstance(data, dict):
            raise ValueError("invalid stats response")
        return data

    def _ring(self, records, now) -> list[Packet]:
        if not isinstance(records, list):
            return []
        seen = {}
        packets = []
        for parent in records[-50:]:
            if not isinstance(parent, dict):
                continue
            copies = parent.get("duplicates")
            for item in [parent] + (copies[-32:] if isinstance(copies, list) else []):
                if not isinstance(item, dict):
                    continue
                packet = _packet(item, now, 0)
                if packet is None:
                    continue
                # Keep a stable ID if the forwarding outcome changes between
                # polls. Equal observations still count once per RF copy.
                key = replace(packet, transmitted=None)
                group = seen.setdefault(key, [])
                previous = self._seen.get(key, ())
                if len(group) < len(previous):
                    old = previous[len(group)]
                    current = replace(packet, id=old.id)
                    if current != old:
                        packets.append(current)
                else:
                    current = replace(packet, id=self._next)
                    packets.append(current)
                    self._next -= 1
                group.append(current)
        self._seen = seen
        return sorted(packets, key=lambda packet: packet.ts)

    def read(self) -> tuple[dict, list[Node], list[Packet]]:
        data = self._fetch()
        now = time.time()
        nodes = []
        neighbors = data.get("neighbors")
        if isinstance(neighbors, dict):
            nodes = _nodes(((key, row) for key, row in neighbors.items()
                            if isinstance(row, dict)), now)
        values = _gauges(data)
        if not values and not nodes and not isinstance(data.get("recent_packets"), list):
            raise ValueError("unsupported stats schema")
        return values, nodes, self._ring(data.get("recent_packets"), now)


class Archive:
    """Poll a bounded ID interval. Never read payloads, message tables or key material."""

    def __init__(self, path: Path):
        self.path = path
        self._file = self._high = None

    @staticmethod
    def _adverts(db, now):
        columns = {row[1] for row in db.execute("PRAGMA table_info(adverts)")}
        if not {"pubkey", "last_seen"} <= columns:
            return []
        # Older archives lack contact_type and some RF evidence fields.
        optional = ("node_name", "is_repeater", "contact_type", "zero_hop", "route_type", "rssi", "snr")
        fields = ", ".join(["pubkey", "last_seen"] + [k for k in optional if k in columns])
        rows = db.execute(f"SELECT {fields} FROM adverts ORDER BY last_seen DESC LIMIT ?", (_NODE_LIMIT,))
        return _nodes(((row["pubkey"], dict(row)) for row in rows), now)

    def read(self) -> tuple[list[Packet], list[Node], str]:
        info = self.path.stat()
        source = info.st_dev, info.st_ino
        uri = self.path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.2)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            columns = {row[1] for row in db.execute("PRAGMA table_info(packets)")}
            if not {"id", "timestamp", "type", "route", "rssi"} <= columns:
                raise ValueError("unsupported packets schema")
            high = db.execute("SELECT max(id) FROM packets").fetchone()[0] or 0
            reset = self._high is not None and (source != self._file or high < self._high)
            warning = "archive reset" if reset else ""
            if self._high is None or reset:
                low = max(0, high - 2000)
                if low and not reset:
                    prior = db.execute(
                        "SELECT timestamp FROM packets WHERE id<=? ORDER BY id DESC LIMIT 1", (low,)
                    ).fetchone()
                    if prior and _number(prior[0], time.time() - 900):
                        warning = "archive backfill capped"
            else:
                low = max(self._high, high - 512)
                if low > self._high:
                    warning = f"skipped {low - self._high} archive IDs"
            optional = ("snr", "is_duplicate", "original_path", "transmitted")
            fields = ", ".join(["id", "timestamp", "type", "route", "rssi"]
                               + [k for k in optional if k in columns])
            if "raw_packet" in columns:
                fields += ", CASE WHEN type=4 AND route=1 THEN substr(raw_packet,1,4) END AS header_prefix"
            # Locally originated rows use synthetic zero signal. transmitted=1
            # on a received row records forwarding, not end-to-end delivery.
            rows = db.execute(
                f"""SELECT {fields} FROM packets WHERE id>? AND id<=?
                     AND rssi<0 ORDER BY id""", (low, high)
            )
            now = time.time()
            packets = []
            for row in rows:
                packet = _packet(dict(row), now, row["id"])
                if packet:
                    packets.append(packet)
            nodes = self._adverts(db, now)
        self._file, self._high = source, high
        return packets, nodes, warning
