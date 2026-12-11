"""Table projections shared by curses and one-shot reports."""
from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from statistics import median

from .channels import MAX_MESSAGES
from .models import Message, Node, Packet
from .monitor import Snapshot
from .mqtt import BROKERS, delivery

TABS = ("Top", "Packets", "Neighbors", "Channels", "Contacts", "G3", "Senders", "Reach")
GROUPS = ("type", "last hop", "route")
WINDOWS = (10, 60, 900)
POST_WINDOWS = (900, 3600, 21600, 86400, 0)


class HopNames:
    """Local candidates only. A short flood prefix is never a verified identity."""

    def __init__(self, nodes):
        self.matches: dict[str, list[Node]] = defaultdict(list)
        for n in nodes:
            key = n.id.partition("~")[0].upper()
            for length in (2, 4, 6):
                if len(key) >= length:
                    self.matches[key[:length]].append(n)

    def label(self, prefix):
        hits = self.matches.get(prefix.upper(), ())
        raw = f"{prefix} / {len(prefix) // 2}B"
        if len(hits) > 1:
            return raw + " ambiguous"
        if hits and hits[0].role == "Repeater" and hits[0].name not in ("", hits[0].id):
            return f"{raw} {hits[0].name}?"
        return raw

    def describe(self, prefix):
        hits = self.matches.get(prefix.upper(), ())
        label = self.label(prefix)
        if not hits:
            return f"{label}   No local match"
        candidates = [n for n in hits if n.role == "Repeater"]
        if len(hits) == 1:
            return f"{label}   [{hits[0].id}]" if candidates else f"{label}   No repeater match"
        choices = ", ".join(f"{n.name} [{n.id}]" for n in candidates[:5])
        if len(candidates) > 5:
            choices += f" and {len(candidates)-5} more"
        return f"{label}   {len(hits)} matching nodes. Repeaters: {choices or 'none'}"


@dataclass(frozen=True, slots=True)
class Row:
    key: str
    cells: tuple
    notes: tuple[str, ...] = ()
    packet: Packet | None = None
    hops: HopNames | None = None
    message: Message | None = None
    scope: tuple[str, str | None] | None = None

    @property
    def detail(self):
        # Only format detailed local timestamps when an operator opens a row.
        if self.message:
            m = self.message
            route = [" > ".join(m.path)] if m.path else []
            if m.path and self.hops:
                route.extend(f"{i}. {self.hops.describe(p)}" for i, p in enumerate(m.path, 1))
            return (stamp(m.ts, True), f"{m.channel}   {m.sender or '(unnamed)'} (claimed name)",
                    m.text, "", f"Incoming relays   {fmt(m.hops)}   {m.evidence}",
                    f"Arrival SNR   {fmt(m.snr)} dB", *route,
                    "Paths describe a saved incoming copy. A ? marks a candidate repeater.",
                    "A missing count or default zero cannot prove direct reception.",
                    "Arrival signal describes the final hop. Recipient count is unknown.")
        if self.packet is None:
            return self.notes
        p = self.packet
        path = " > ".join(p.path) if p.path else last_hop(p)
        hops = tuple(f"{i}. {self.hops.describe(prefix)}" for i, prefix in
                     enumerate(p.path or (), 1)) if self.hops else ()
        return (f"{stamp(p.ts, True)}   {p.kind} / {p.route}   record {p.id}",
                f"Received {fmt(p.rssi)} dBm   SNR {fmt(p.snr)} dB",
                f"Duplicate {yn(p.duplicate)}   Marked transmitted {yn(p.transmitted)}",
                f"Incoming flood path   {path}",
                *hops,
                "A ? marks a possible repeater in the local inventory. The last hop is listed last.",
                "A transmitted flag does not establish delivery. "
                "Path prefixes can collide. Signal describes local reception.")


@dataclass
class Table:
    # Width 0 expands. Negative widths right-align numbers.
    columns: tuple[tuple[str, int], ...]
    rows: list[Row]
    empty: str
    caption: str


def fmt(value):
    if value is None:
        return "--"
    return f"{value:.1f}" if isinstance(value, float) else str(value)


@lru_cache(maxsize=1024)
def stamp(ts: float, full=False):
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S %Z" if full else "%H:%M:%S", time.localtime(ts))
    except (OverflowError, OSError, ValueError):
        return "--"


def age(seconds):
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m"), (1, "s")):
        if seconds >= size:
            return f"{int(seconds // size)}{unit}"
    return "0s"


def yn(value):
    return "--" if value is None else ("yes" if value else "no")


def last_hop(p, hops=None):
    if p.path is None:
        return "Unknown" if p.route == "Flood" else "N/A"
    if not p.path:
        return "Zero-hop"
    return hops.label(p.path[-1]) if hops else f"{p.path[-1]} / {len(p.path[-1]) // 2}B"


def group_key(p: Packet, group: int) -> str:
    if group == 1:
        return last_hop(p)
    return p.route if group == 2 else f"{p.kind} / {p.route}"


def med(values):
    present = [v for v in values if v is not None]
    return median(present) if present else None


def count(values):
    present = [v for v in values if v is not None]
    return sum(present) if present else None


def top(data, packets, window, group):
    hops = HopNames(data.nodes) if group == 1 else None
    groups = defaultdict(list)
    for p in packets:
        groups[group_key(p, group)].append(p)
    rows = []
    for name, items in groups.items():
        dup = count(p.duplicate for p in items)
        tx = count(p.transmitted for p in items)
        snr = med(p.snr for p in items)
        rssi = med(p.rssi for p in items)
        last = int(data.now - max(p.ts for p in items))
        # Preserve a stable group key even if the inventory changes mid-drill.
        label = last_hop(items[0], hops) if hops else name
        rows.append(Row(name, (label, len(items), dup, tx, rssi, snr, last)))
    total = len(packets) if packets or data.source != "none" else "--"
    return Table((("Group", 0), ("RX", -6), ("Dup", -5), ("Fwd", -5), ("dBm", -7),
                  ("SNR", -6), ("Age", -5)), rows,
                 "No received packets in this window. Check sources on 6 G3.",
                 f"{age(window)} by {GROUPS[group]}   {total} RX   signal medians")


def packet_table(packets, window, drill, nodes=()):
    hops = HopNames(nodes)
    rows = []
    for p in packets:
        rows.append(Row(str(p.id), (p.ts, p.kind, p.route, last_hop(p, hops), p.rssi, p.snr,
                                    yn(p.duplicate), yn(p.transmitted)),
                        packet=p, hops=hops))
    return Table((("Time", 8), ("Type", 10), ("Route", 8), ("Last hop", 0),
                  ("dBm", -6), ("SNR", -5), ("Dup", 4), ("Fwd", 4)), rows,
                 "No matching receptions. Check the window and sources.",
                 f"{age(window)} RX   {drill or 'All traffic'}")


def inventory(data: Snapshot, companions: bool, direct: bool):
    rows = []
    for n in data.nodes:
        if (n.role == "Repeater") == companions:
            continue
        if direct and n.evidence != "Zero-hop history":
            continue
        cells = (n.name, n.id, n.role if companions else n.rssi, n.evidence, int(data.now - n.ts))
        if not companions:
            cells += (n.snr,)
        rows.append(Row(n.id, cells,
                        (f"{n.name}   {n.id}   {n.role}",
                         f"Last seen   {stamp(n.ts, True)}",
                         f"Evidence   {n.evidence}",
                         f"Stored signal   {fmt(n.rssi)} dBm   SNR {fmt(n.snr)} dB",
                         "Zero-hop history can predate the latest advert. Stored signal can "
                         "also be older. A learned name is not proof of an active session.")))
    caption = ("Advertised roles / 7 Senders for channel activity" if companions else
               "Repeaters / stored signal may predate last seen")
    if direct:
        caption = "Zero-hop history / may predate last seen"
    cols = (("Name", 0), ("Short ID", 13), ("Role", 10) if companions else ("dBm", -6),
            ("Evidence", 16), ("Age", -6))
    if not companions:
        cols += (("SNR", -6),)
    return Table(cols,
                 rows, "No matching adverts. A node may be learned through other stations.", caption)


def saved_posts(data, channel, window, sender=None):
    return [m for m in data.messages if (not channel or m.channel == channel)
            and (sender is None or sender == m.sender)
            and (not window or data.now - m.ts < window)]


def transcript(data, channel, sender=None, window=0):
    hops = HopNames(data.nodes)
    posts = saved_posts(data, channel, window, sender)
    rows = [Row(m.id, (m.ts, m.channel, m.sender or "(unnamed)", m.hops, m.text),
                message=m, hops=hops) for m in posts]
    empty = ("Channel reader off. Set channels in TOML and pass --config."
             if "channels" not in data.health else "No saved matches. Check GUI archive status on 6 G3.")
    label = "saved inbound messages" if sender is None else f"{sender} / {age(window) if window else 'saved'}"
    return Table((("When", 8), ("Channel", 13), ("Sender", 13), ("Hops", -5),
                  ("Message", 0)), rows, empty, f"{channel or 'All allowed'} / {label}")


def activity(data, channel, window, by_channel=False):
    """Aggregate claimed names within each feed. Never merge with advert identities."""
    posts = [m for m in saved_posts(data, channel, window) if by_channel or m.sender]
    groups = defaultdict(list)
    for m in posts:
        groups[(m.channel, None if by_channel else m.sender)].append(m)
    rows = []
    for scope, items in groups.items():
        feed, sender = scope
        newest = max(items, key=lambda m: m.ts)
        counts = [m.hops for m in items if m.hops is not None]
        paths = {m.path for m in items if m.path}
        common = (len(items), len(counts), med(counts), max(counts, default=None),
                  len(paths) or None, int(max(0, data.now - newest.ts)))
        if by_channel:
            cells = (feed, len({m.sender for m in items if m.sender}), *common)
        else:
            cells = (sender, feed, *common, newest.hops, newest.snr)
        rows.append(Row(repr(scope), cells, scope=scope))
    cols = (("Channel", 0), ("Names", -6)) if by_channel else (("Sender", 0), ("Channel", 11))
    cols += (("Msgs", -5), ("Known", -6), ("Med", -5), ("Max", -4),
             ("Paths", -6), ("Age", -5))
    if not by_channel:
        cols += (("Last", -5), ("SNR", -6))
    label = "saved" if not window else age(window)
    # This is a global limit, so even a quiet channel can have incomplete history.
    if len(data.messages) >= MAX_MESSAGES and (not window or
            data.now - min(m.ts for m in data.messages) < window):
        label += " capped"
    known = sum(m.hops is not None for m in posts)
    with_path = sum(bool(m.path) for m in posts)
    caption = f"{label} {channel or 'all feeds'}"
    if posts:
        caption += f"  {known}/{len(posts)} hop counts  {with_path} with paths"
    if not by_channel:
        caption += "  claimed names"
    empty = ("Channel reader off. Set channels in your profile." if "channels" not in data.health
             else "No matching posts. Press w to change the time span." if by_channel
             else "No named posts. Try w for another span or 4 for all posts.")
    return Table(cols, rows, empty, caption)


def board(data: Snapshot):
    rows = []
    gui = {k: stamp(v, True) for k, v in (("RX log written", data.gui_rx_at),
                                         ("messages written", data.saved_at)) if v}
    if data.gui_lag:
        gui["warning"] = "Radio active, GUI RX log idle for 5m or more"
    computed = {k: data.rates[k] for k in ("forward_latency_ms", "tx_airtime_pct", "rx_airtime_pct")
                if k in data.rates}
    mqtt = {}
    for broker in BROKERS:
        receipt = data.mqtt.get(broker.source)
        mqtt[broker.name + " server"] = broker.server
        mqtt[broker.name + " delivery"] = delivery(data, broker)
        if receipt:
            mqtt[broker.name + " last packet"] = stamp(receipt.packet, True) if receipt.packet else "--"
            mqtt[broker.name + " last seen"] = stamp(receipt.seen, True) if receipt.seen else "--"
            mqtt[broker.name + " packets/h"] = fmt(receipt.hourly)
    radio = {}
    for key, value in data.stats.items():
        if key.startswith("mqtt_"):
            mqtt[key[5:]] = stamp(value, True) if key.endswith("last_bucket") else value
        else:
            radio[key] = value
    wireless = {k[5:]: v for k, v in data.host.items() if k.startswith("wifi_")}
    host = {k: v for k, v in data.host.items() if not k.startswith("wifi_")}
    for source, values in (("Sources", {k: v.label(k, data.now) for k, v in data.health.items()}),
                           ("GUI", gui), ("Interval", computed), ("Radio", radio), ("Board", host),
                           ("WiFi", wireless), ("MQTT", mqtt)):
        for key, value in values.items():
            label = key.replace("_", " ")
            if key.startswith("service_"):
                label = key.removeprefix("service_").replace("_", "-")
            label_source = "Service" if key.startswith("service_") else source
            rows.append(Row(f"{source}:{key}", (label_source, label, value),
                            (label_source, key, fmt(value))))
    return Table((("Source", 9), ("Metric", 29), ("Reading", 0)), rows,
                 "No sources configured.", "Source health / radio / local host / services")
