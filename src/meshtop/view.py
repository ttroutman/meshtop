"""Terminal-independent screen model. All received text is inert at this boundary."""
from __future__ import annotations

import textwrap
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files

from . import tables as t
from .channels import MAX_MESSAGES
from .monitor import Snapshot
from .mqtt import BROKERS, delivery

MIN_WIDTH, MIN_HEIGHT = 66, 15
DEFAULT_SORT = ((1, True), (0, True), (4, False), (0, True), (4, False), (None, False),
                (2, True), (2, True))
HELP = (
    "1-8 / Tab     Change screen     Up/Down or j/k   Select",
    "7 Senders     Activity by name and channel. 8 Reach by channel.",
    "7/8           w time span   m messages   p max hops   a recent",
    "Enter         Reach -> Senders -> posts -> path. Esc returns.",
    "Hops count incoming relays. Last is the latest hop count.",
    "Known = posts with counts. Paths = distinct saved routes.",
    "Names are unverified. Capped means older posts may be missing.",
    "PgUp/PgDn     Scroll            Home or f        Follow first row",
    "Enter         Inspect row       Esc              Back / clear filter",
    "/             Filter rows       s / r            Sort column / reverse",
    "Space         Freeze display    w on 1/2         10s / 1m / 15m",
    "g on Top      Type, last-hop prefix or route. Enter opens packets.",
    "g on nodes    Toggle zero-hop history.   c on 4/7   Cycle feed",
    "h             Operator guide    ?                Toggle keyboard help",
    "q             Quit              Esc              Close help",
    "",
    "RX counts include copies. Dup and Fwd count known flags only.",
    "Fwd means marked transmitted. Delivery is unknown. -- means missing.",
    "Counts use the selected window. Rates use the last station interval.",
    "Traffic strips use the same scale, oldest to newest. A dot is empty.",
    "Wi-Fi shows local link health. MQTT tracks analyzer receipts.",
    "FRESH = packet in 2m. QUIET = seen in 10m. STALE = older.",
    "A name with ? is a possible local match. Enter shows path IDs.",
    "Ambiguous means multiple known nodes share a short prefix.",
    "Age is time since observation. The footer shows time since each poll.",
    "G3 includes service and radio counters. Use / to find a metric.",
    "All times use this machine's local timezone. No transmit commands.",
)


@lru_cache(maxsize=1)
def guide():
    return files("meshtop").joinpath("GUIDE.md").read_text(encoding="utf-8")


@lru_cache(maxsize=2)
def guide_lines(width):
    # Join hard-wrapped Markdown paragraphs before adapting to the terminal.
    blocks = []
    for line in guide().splitlines():
        if (not blocks or not blocks[-1] or not line or line.startswith(("#", "- ", "    "))
                or line[:1].isdigit() or blocks[-1].startswith("#")):
            blocks.append(line)
        else:
            blocks[-1] += " " + line.strip()
    return [line for block in blocks for line in wrap(block.replace("**", "").replace("`", ""), width)]


def plain(value) -> str:
    text = str(value)
    if text.isascii() and text.isprintable():
        return text
    return "".join(c if c.isprintable() else " " for c in text)


def fit(value, width, right=False):
    text = plain(value)
    if text.isascii():
        chunk = text[:width]
        return chunk.rjust(width) if right else chunk.ljust(width)
    cells, end = 0, 0
    for c in text:
        step = 0 if unicodedata.combining(c) else 1 + (unicodedata.east_asian_width(c) in "WF")
        if cells + step > width:
            break
        cells += step
        end += 1
    pad = " " * (width - cells)
    return pad + text[:end] if right else text[:end] + pad


def wrap(text, width):
    text = plain(text)
    if text.isascii():
        return textwrap.wrap(text, width) or [""]
    # Keep wide glyphs intact, including in the detail view.
    lines = []
    while text:
        chunk = fit(text, width).rstrip() or text[:1]
        lines.append(chunk)
        text = text[len(chunk):].lstrip()
    return lines


def bar(ratio, size):
    n = min(size, max(0, round(size * ratio)))
    return "[" + "=" * n + "." * (size - n) + "]"


def metrics(data: Snapshot, width):
    def unavailable(source):
        state = data.health.get(source)
        if not state:
            return "OFF"
        if state.issue == "pending":
            return "WAIT"
        if state.label(source, data.now).startswith("OK"):
            return ""
        return "STALE" if state.success is not None else "UNAVAILABLE"

    # The frame indents both rows by one cell. Never clip the sign or unit of
    # the final reading, or display cached readings as current after a failure.
    limit = width - 1
    host_issue, stats_issue = unavailable("host"), unavailable("stats")
    h = {} if host_issue else data.host
    s = {} if stats_issue else data.stats
    cpu, temp = h.get("cpu_busy_pct"), h.get("cpu_temp_c")
    mem, total = h.get("mem_available_mib"), h.get("mem_total_mib")
    radio = "disconnected" if s.get("modem_disconnected") else s.get("radio_status", "")
    mode = s.get("repeater_mode", "")
    fields = []
    if host_issue:
        fields.append("Host " + host_issue)
    else:
        fields.append(f"CPU {t.fmt(cpu)}%" + (f" {t.fmt(temp)}C" if temp is not None else ""))
        if mem is not None:
            fields.append(f"RAM {int(mem)} MiB avail")
    if stats_issue:
        fields.append("Stats " + stats_issue)
    elif radio or mode:
        fields.append(f"Radio {radio.upper()} {mode.upper()}".strip())
    line = "  ".join(fields)
    if "noise_floor_dbm" in s:
        noise = f"  Noise {t.fmt(s['noise_floor_dbm'])} dBm"
        if len(line + noise) > limit:
            line = line.replace("Radio ", "RF ").replace(" MiB avail", "MiB avail")
            noise = noise.replace(" dBm", "dBm")
        if len(line + noise) <= limit:
            line += noise
    if cpu is not None and limit - len(line) >= 8:
        line = line.replace("CPU ", "CPU " + bar(cpu / 100, min(9, limit-len(line)-3)) + " ")
    if mem is not None and total and limit - len(line) >= 12:
        line = line.replace("RAM ", "RAM " + bar(1 - mem / total, 9) + " ")

    if stats_issue:
        boot = h.get("service_mesh_edge_command_boot", "").partition(" / ")[0]
        if (boot in ("activating", "failed") and "stats" in data.health
                and data.health["stats"].issue == "stats HTTP 401"):
            return line, f"Stats HTTP 401  /  edge boot {boot}  /  see 6 G3"
        return line, "Station rates unavailable"
    r = data.rates
    if not r and any(k in s for k in ("rx_count", "forwarded_count")):
        latest = "Station/min needs two samples"
    else:
        latest = f"Station/min  RX {t.fmt(r.get('rx_count'))}  Fwd {t.fmt(r.get('forwarded_count'))}"
    optional = []
    for key, label in (("dropped_count", "Drop"), ("crc_error_count", "CRC")):
        if key in r or (r and key in s):
            optional.append(f"{label} {t.fmt(r.get(key))}")
    if "router_queue_depth" in s:
        optional.append(f"Q {t.fmt(s['router_queue_depth'])}")
    for direction in ("tx", "rx"):
        key = direction + "_airtime_pct"
        if key in r:
            optional.append(f"{direction.upper()} air {t.fmt(r[key])}%")
    for key, label in (("rx_count", "RX"), ("forwarded_count", "Fwd")):
        if key in s:
            optional.append(f"{label} total {t.fmt(s[key])}")
    for field in optional:
        if len(latest) + len(field) + 2 <= limit:
            latest += "  " + field
    return line, latest


def traffic(data, window, width):
    """Three strips with a shared peak. Absence of flags is not a measured zero."""
    target = min(60, width - 13)
    step = (window + target - 1) // target
    bins = (window + step - 1) // step
    series = [[0] * bins for _ in range(3)]
    known = [False] * 3
    for p in data.packets:
        lag = data.now - p.ts
        if not 0 <= lag < window:
            continue
        i = bins - 1 - int(lag / step)
        for j, flag in enumerate((True, p.duplicate, p.transmitted)):
            if flag is not None:
                known[j] = True
                series[j][i] += int(flag)
    peak = max(series[0])
    if not peak:
        return []
    marks = ".:-=+*#%@"
    lines = [f" All RX   {step}s per cell   peak {peak}   oldest -> newest"]
    for label, bucket, present in zip(("RX", "Dup", "Fwd"), series, known):
        strip = "".join(marks[(n * (len(marks)-1) + peak-1) // peak] for n in bucket)
        lines.append(f" {label:<5}{strip if present else '--'}")
    return lines


def health(data, width):
    """Keep failures visible before routine poll ages, even on a narrow screen."""
    parts = []
    for k, state in data.health.items():
        if k.startswith("reach_") or any(b.source == k for b in BROKERS):
            continue  # Separate delivery strips and G3 source rows.
        status = state.label(k, data.now)
        urgency = 2 if status.startswith("OK") else 1 if status == "pending" else 0
        parts.append((urgency, k, status.removeprefix(k + " ")))
    if not parts:
        return ("6 G3 details" if data.health else "No enabled sources")[:max(0, width)]
    parts.sort(key=lambda p: p[0])
    full = "  ".join(f"{k} {s}" for _, k, s in parts)
    if len(full) <= width:
        return full
    brief = []
    for _, k, status in parts:
        status = status.partition(" / last OK")[0].removeprefix("OK ")
        status = status.replace("connection refused", "refused").replace("file missing", "missing")
        status = status.replace("permission denied", "denied").replace("invalid data or settings", "invalid")
        brief.append(f"{k} {status}")
    while brief:
        text = "  ".join(brief)
        if len(brief) < len(parts):
            text += "  +more on 6"
        if len(text) <= width:
            return text
        brief.pop()
    return "6 G3 details"[:max(0, width)]


def network(data, width):
    """Fixed-height rows for the local link and the two G3 delivery paths."""
    status = data.health.get("host")
    h = data.host if status and status.label("host", data.now).startswith("OK") else {}
    link = h.get("wifi_link", "unknown")
    signal = h.get("wifi_signal_dbm")
    errors = h.get("wifi_errors_interval")
    drops = h.get("wifi_drops_interval")
    if not status:
        state = "OFF"
    elif status.issue or not status.label("host", data.now).startswith("OK"):
        state = "WAIT" if status.issue == "pending" else "STALE"
    elif link in ("down", "disconnected"):
        state = "DOWN"
    elif link not in ("up", "associated"):
        state = "UNKNOWN"
    elif errors or drops:
        state = "ERRORS" if errors else "DROPS"
    elif signal is not None and signal <= -75:
        state = "WEAK"
    else:
        state = "UP"
    line = f" Wi-Fi {state:<7}"
    if "wifi_interface" in h:
        line += " " + h["wifi_interface"]
    # Reserve the full width of numeric fields before allocating SSID cells.
    suffix = ""
    if signal is not None:
        suffix = f"  {t.fmt(signal)} dBm"
    elif "wifi_quality_raw" in h:
        suffix = f"  qual {h['wifi_quality_raw']}"
    ssid = h.get("wifi_ssid", "")
    budget = width - len(line + suffix) - (10 if ssid else 0)
    counts = f"  err {t.fmt(errors)} drop {t.fmt(drops)}"
    show_counts = bool(errors or drops) and len(counts) <= budget
    if show_counts:
        budget -= len(counts)
    rx, tx = h.get("wifi_rx_kib_s"), h.get("wifi_tx_kib_s")
    rates = f"  RX {t.fmt(rx)} TX {t.fmt(tx)} KiB/s"
    if rx is not None and tx is not None and len(rates) <= budget:
        suffix += rates
        budget -= len(rates)
    if show_counts or (errors == drops == 0 and len(counts) <= budget):
        suffix += counts
    if ssid:
        room = width - len(line + suffix) - 2
        name = fit(ssid, room).rstrip()
        if name != ssid.rstrip():
            name = fit(ssid, room - 1).rstrip() + "~"
        line += "  " + name
    line += suffix
    yield line, "nav" if state in ("UP", "OFF", "WAIT") else "warn"

    stats = data.health.get("stats")
    for broker in BROKERS:
        state = delivery(data, broker)
        item = data.mqtt.get(broker.source) if state in ("FRESH", "QUIET", "STALE") else None
        line = f" MQTT  {broker.name:<9} {broker.server:<22} {state:<7}"
        optional = []
        if item:
            optional.append("pkt " + (t.age(data.now - item.packet) if item.packet else "--"))
            if item.hourly is not None:
                optional.append(f"{item.hourly}/h")
        if stats and stats.label("stats", data.now).startswith("OK"):
            local = data.stats.get(f"mqtt_{broker.source}_messages_10m")
            if local is not None:
                optional.append(f"local {t.fmt(local)}/10m")
        if item and item.seen:
            optional.append("seen " + t.age(data.now - item.seen))
        for field in optional:
            if len(line) + len(field) + 2 <= width:
                line += "  " + field
        yield line, "muted" if state == "FRESH" else ("body" if state in ("OFF", "WAIT") else "warn")


def reach_rows(data):
    """Never combine analyzer counts or infer coverage from message paths."""
    yield " STATION / 24h     Direct observers    Farthest     Two-way est.", "nav"
    for b in BROKERS:
        key = "reach_" + b.source
        status = data.health.get(key)
        label = status.label(key, data.now) if status else "off"
        item = data.reach.get(b.source)
        if not item or not label.startswith("OK"):
            yield f" {b.name:<18}{label}", "warn" if status else "body"
            continue
        dist = "--" if item.farthest_km is None else f"{item.farthest_km:.2f} km"
        yield (f" {b.name:<18}{t.fmt(item.observers):>16}{dist:>12}"
               f"{t.fmt(item.bidirectional):>17}"), "body"
    yield " Incoming posts / relay counts only. Delivery and range unknown.", "nav"


def archive_line(data):
    def since(ts):
        return t.age(data.now - ts) if ts else "--"
    newest = max((m.ts for m in data.messages), default=None)
    return (f" GUI RX {since(data.gui_rx_at)}   file {since(data.saved_at)}"
            f"   last allowed {since(newest)}   saved {len(data.messages)}/{MAX_MESSAGES}")


@dataclass
class View:
    station: str
    demo: bool
    channels: tuple[str, ...]
    tab: int = 0
    window: int = 60
    group: int = 0
    channel: int = 0
    direct: bool = False
    drill: str = ""
    query: str = ""
    editing: bool = False
    help: str = ""
    frozen: Snapshot | None = None
    detail: t.Row | None = None
    selected: str | None = None
    offset: int = 0
    scroll: int = 0
    span: int = 21600
    scope: tuple[str, str | None] | None = None
    page_size: int = 1

    def __post_init__(self):
        self.stack = []
        self.switch(self.tab)

    def reset(self):
        self.selected = self.detail = None
        self.offset = self.scroll = 0

    def switch(self, tab):
        self.stack.clear()
        self.scope = None
        self.tab = tab
        self.sort, self.reverse = DEFAULT_SORT[tab]
        self.drill = self.query = ""
        self.direct = False
        self.reset()

    def descend(self, tab, row):
        state = {k: getattr(self, k) for k in (
            "tab", "sort", "reverse", "drill", "query", "direct", "channel", "selected",
            "offset", "scope", "span", "window")}
        state["selected"] = row.key
        self.stack.append(state)
        self.tab = tab
        self.sort, self.reverse = DEFAULT_SORT[tab]
        self.query = ""
        self.scope = row.scope
        self.drill = row.key if tab == 1 else ""
        self.reset()

    def table(self, data):
        channel = self.scope[0] if self.scope else (self.channels[self.channel-1] if self.channel else "")
        if self.tab in (0, 1):
            packets = [p for p in data.packets if 0 <= data.now - p.ts < self.window
                       and (not self.drill or t.group_key(p, self.group) == self.drill)]
            if self.tab == 0:
                table = t.top(data, packets, self.window, self.group)
            else:
                table = t.packet_table(packets, self.window, self.drill, data.nodes)
        elif self.tab in (2, 4):
            table = t.inventory(data, self.tab == 4, self.direct)
        elif self.tab == 3:
            table = t.transcript(data, channel, self.scope[1] if self.scope else None,
                                 self.span if self.scope else 0)
        elif self.tab in (6, 7):
            table = t.activity(data, channel if self.tab == 6 else "", self.span, self.tab == 7)
        else:
            table = t.board(data)
        if self.query:
            q = self.query.casefold()
            table.rows = [r for r in table.rows if q in " ".join(map(str, r.cells)).casefold()]
            table.empty = "No matches. Esc clears the filter."
        if self.tab in (6, 7):
            table.rows.sort(key=lambda row: row.cells[7])
        if self.sort is not None:
            idx = self.sort
            # Keep missing values at the bottom in either direction.
            def order(row):
                value = row.cells[idx]
                if isinstance(value, str):
                    value = value.casefold()
                return (value is not None if self.reverse else value is None,
                        isinstance(value, str), value)
            table.rows.sort(key=order, reverse=self.reverse)
        return table

    def index(self, rows):
        if self.selected is not None:
            for i, row in enumerate(rows):
                if row.key == self.selected:
                    return i
            self.selected = None
        return 0

    def key(self, key, live, height):
        """Return False only when the caller should exit."""
        data = self.frozen or live
        if self.editing:
            if key in ("\n", "\r", "KEY_ENTER", "\x1b"):
                self.editing = False
                if key == "\x1b":
                    self.query = ""
            elif key in ("KEY_BACKSPACE", "\b", "\x7f"):
                self.query = self.query[:-1]
            elif len(key) == 1 and key.isprintable() and len(self.query) < 80:
                self.query += key
            self.reset()
            return True
        if key == "q":
            return False
        if key in ("?", "h"):
            self.help = "" if self.help == key else key
            self.scroll = 0
            return True
        step = {"KEY_UP": -1, "k": -1, "KEY_DOWN": 1, "j": 1,
                "KEY_PPAGE": -max(1, height-9), "KEY_NPAGE": max(1, height-9)}
        if self.help or self.detail:
            if key in ("\x1b", "\n", "\r", "KEY_ENTER"):
                if self.help:
                    self.help = ""
                else:
                    self.detail = None
                self.scroll = 0
            elif key in ("KEY_HOME", "KEY_END"):
                self.scroll = 0 if key == "KEY_HOME" else 100000
            else:
                self.scroll = max(0, self.scroll + step.get(key, 0))
            return True
        if key in tuple("12345678"):
            self.switch(int(key)-1)
        elif key == "\t":
            self.switch((self.tab + 1) % len(t.TABS))
        elif key == " ":
            self.frozen = None if self.frozen else live
        elif key == "\x1b":
            if self.query:
                self.query = ""
                self.reset()
            elif self.stack:
                for k, value in self.stack.pop().items():
                    setattr(self, k, value)
        elif key == "/":
            self.editing = True
            self.query = ""
            self.reset()
        elif key == "g" and self.tab in (0, 2, 4):
            if self.tab == 0:
                self.group = (self.group + 1) % len(t.GROUPS)
            else:
                self.direct = not self.direct
            self.reset()
        elif key == "c" and self.tab in (3, 6) and not self.scope:
            self.channel = (self.channel + 1) % (1 + len(self.channels))
            self.reset()
        elif key == "w" and self.tab in (0, 1):
            self.window = t.WINDOWS[(t.WINDOWS.index(self.window) + 1) % len(t.WINDOWS)]
            self.reset()
        elif key == "w" and self.tab in (6, 7):
            self.span = t.POST_WINDOWS[(t.POST_WINDOWS.index(self.span) + 1) % len(t.POST_WINDOWS)]
            self.reset()
        elif key in ("m", "p", "a") and self.tab in (6, 7):
            self.sort, self.reverse = {"m": (2, True), "p": (5, True), "a": (7, False)}[key]
            self.reset()
        elif key in ("f", "KEY_HOME"):
            self.reset()
        elif key == "r":
            self.reverse = not self.reverse
            if self.sort is None:
                self.sort = 0
        elif key == "s":
            cols = self.table(data).columns
            self.sort = 0 if self.sort is None else (self.sort + 1) % len(cols)
        elif key in step or key in ("KEY_END", "\n", "\r", "KEY_ENTER"):
            rows = self.table(data).rows
            if not rows:
                return True
            i = self.index(rows)
            if key in step or key == "KEY_END":
                step.update(KEY_PPAGE=-self.page_size, KEY_NPAGE=self.page_size)
                i = len(rows)-1 if key == "KEY_END" else max(0, min(len(rows)-1, i + step[key]))
                self.selected = rows[i].key
            elif self.tab in (0, 6, 7):
                self.descend({0: 1, 6: 3, 7: 6}[self.tab], rows[i])
            else:
                self.selected = rows[i].key
                self.detail = rows[i]
        return True

    def frame(self, live, width, height):
        data = self.frozen or live
        if width < MIN_WIDTH or height < MIN_HEIGHT:
            return [("warn", fit(f"Need {MIN_WIDTH}x{MIN_HEIGHT} or larger / q quits", width))]
        lines = []
        def add(text="", style="body"):
            lines.append((style, fit(text, width)))

        mode = "DEMO" if self.demo else "LIVE"
        if self.frozen:
            mode += " / FROZEN"
        title = f" MeshTop   /   {self.station}"
        right = f"{mode}    {t.stamp(data.now)} "
        add(fit(title, width - len(right)) + right, "title")
        tabs = t.TABS if width >= 80 else ("Top", "Pkts", "Nbrs", "Chat", "Peers", "G3", "Senders", "Reach")
        add(" ".join(f"[{i+1} {name}]" if i == self.tab else f"{i+1} {name}"
                     for i, name in enumerate(tabs)), "nav")
        if self.help or self.detail:
            if self.help == "h":
                content = guide_lines(width - 4)
                title = " OPERATOR GUIDE"
            else:
                detail = HELP if self.help else self.detail.detail
                content = [line for item in detail for line in wrap(item, width - 4)]
                title = " KEYBOARD" if self.help else " RECORD / " + t.TABS[self.tab]
            self.scroll = min(self.scroll, max(0, len(content) - (height-5)))
            add(title, "head")
            for line in content[self.scroll:self.scroll+height-5]:
                add("  " + line)
            while len(lines) < height-2:
                add()
            add(f" {self.scroll+1}-{min(len(content), self.scroll+height-5)} of {len(content)}", "muted")
            add(" Esc back   j/k scroll   h guide   ? keys   q quit", "nav")
            return lines

        for line in metrics(data, width):
            add(" " + line)
        if self.tab == 0:
            for line, style in network(data, width):
                add(line, style)
        if self.tab == 7:
            for line, style in reach_rows(data):
                add(line, style)
        if self.tab in (3, 6) or (self.tab == 7 and height >= 18):
            add(archive_line(data), "warn" if data.gui_lag else "nav")
        table = self.table(data)
        rows = table.rows
        index = self.index(rows)
        size = height - len(lines) - 4
        strips = []
        if self.tab == 0 and size >= 9 and rows:
            strips = traffic(data, self.window, width)
            size -= len(strips)
        self.page_size = max(1, size - 1)
        self.offset = max(0, min(index, max(index-size+1, self.offset), len(rows)-size))
        counter = f"{index+1 if rows else 0}/{len(rows)} "
        caption = (f" /{self.query}   " if self.query else " ") + table.caption
        if self.tab == 6 and len(caption) + len(counter) > width:
            caption = caption.removesuffix("  claimed names")
        add(fit(caption, width-len(counter)) + counter, "nav")
        widths = [abs(n) for _, n in table.columns]
        if self.tab == 1 and width >= 78:
            widths[1] = 12
        if self.tab == 6:
            if width < 80:
                widths = [0, 10, 4, 4, 4, 4, 4, 4, 4, 5]
            elif width >= 100:
                widths[1] = 17
        if self.tab in (6, 7) and width >= 98:
            widths[2] += min(18, width - 88)
        widths[widths.index(0)] = width - 2 - sum(widths) - len(widths) + 1

        def layout(cells, header=False):
            formatted = []
            for i, (value, (label, spec), n) in enumerate(zip(cells, table.columns, widths)):
                if header:
                    if len(value) >= n and self.tab == 6:
                        value = {"Known": "#H", "Paths": "Pth", "Msgs": "Msg",
                                 "Last": "Now"}.get(value, value)
                    if i == self.sort:
                        value = value[:n-1] + ("v" if self.reverse else "^")
                elif label == "Time":
                    value = t.stamp(value)
                elif label == "When":
                    value = t.age(data.now - value) + " ago"
                elif label == "Age":
                    value = t.age(value)
                elif label == "Msgs" and n >= 12:
                    value = f"{value:3} " + bar(value / max(1, most), n - 6)
                elif label in ("Channel", "Sender") and fit(value, n).rstrip() != value:
                    value = fit(value, n - 1).rstrip() + "~"
                elif label in ("Group", "Last hop") and (label == "Last hop" or self.group == 1):
                    # Never clip the uncertainty marker from a candidate name.
                    if value.endswith("?"):
                        value = fit(value[:-1], n - 1).rstrip() + "?"
                elif label == "Group" and n >= 25:
                    block = bar(cells[1] / max(1, peak), min(16, n - 21))
                    value = fit(value, n - len(block) - 1) + " " + block
                elif label == "Reading" and cells[1].endswith("pct") and n >= 20:
                    value = bar(value / 100, 10) + f" {value:.1f}%"
                formatted.append(fit(t.fmt(value), n, spec < 0))
            return " ".join(formatted)

        peak = max((row.cells[1] for row in rows), default=1) if self.tab == 0 else 1
        most = max((row.cells[2] for row in rows), default=1) if self.tab in (6, 7) else 1
        add("  " + layout([name for name, _ in table.columns], True), "head")
        if not rows:
            add("  " + table.empty, "muted")
        for i in range(self.offset, min(len(rows), self.offset + size)):
            active = i == index
            add(("> " if active else "  ") + layout(rows[i].cells), "select" if active else "body")
        while len(lines) < height-2-len(strips):
            add()
        for i, line in enumerate(strips):
            add(line, "nav" if i == 0 else "body")
        prefix = "GUI RX idle >5m  " if data.gui_lag else ""
        bad = any(not v.label(k, data.now).startswith("OK") for k, v in data.health.items()
                  if not k.startswith("reach_"))
        if self.tab in (0, 1):
            prefix += f"{data.source.upper()} RX  " + (data.warning + "  " if data.warning else "")
        status = health(data, width - len(prefix) - 1)
        add(" " + prefix + status, "warn" if bad or data.warning or data.gui_lag else "muted")
        action = ("g group  w time", "w time", "g zero-hop", "c channel", "g zero-hop", "s sort",
                  "w time  m msgs  p max  a age", "w time  m msgs  p max  a age")[self.tab]
        if self.tab == 6 and not self.scope:
            action += "  c feed"
        if self.tab == 3 and self.scope:
            action = "s sort"
        hints = "Esc back" if self.stack else "/ find"
        keys = f" {action}  {hints}  Enter  ? keys  q quit"
        if len(keys) > width:
            keys = keys.replace("? keys", "?")
        if len(keys) + 15 <= width:
            keys = keys.replace("? keys", "Space hold  h guide  ?")
        add(f" /{self.query}_" if self.editing else keys, "nav")
        return lines
