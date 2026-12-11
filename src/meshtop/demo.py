"""Reproducible local simulation, with no files, sockets or hardware."""
import math
import random
import time

from .models import Message, Node, Packet
from .monitor import Monitor
from .mqtt import Receipt
from .reach import Reach

CHATS = (
    ("Public", "Juniper", "South ridge is hearing the morning net."),
    ("#local", "River", "The antenna is back on the library roof."),
    ("#regional", "Cedar", "Weather station checked in at daybreak."),
    ("#local", "Hilltop", "Two new nodes heard near the trail."),
    ("Public", "Grove", "Anyone else seeing the new advert?"),
    ("#public", "River", "Received here. Thanks for the update!"),
)


class Demo:
    def __init__(self):
        self.monitor = Monitor(["host", "stats", "archive", "channels", "meshtexas", "comchan"])
        self.last = None
        self.start = int(time.time())

    def sample(self, wait=False):
        now = int(time.time())
        if now == self.last:
            return self.monitor.snapshot(now)
        packets = []
        for n in range(max(now - 899, (self.last or now - 900) + 1), now + 1):
            rng = random.Random(n)
            for i in range(rng.randrange(1, 4)):
                kind = rng.choice(["Channel", "Channel", "Advert", "ACK", "Text", "Path"])
                flood = kind in ("Channel", "Advert") or rng.random() < 0.3
                path = tuple(rng.choices(["7C", "A3", "8B", "3F", "EA"], k=rng.randrange(1, 5)))
                dup = rng.random() < 0.35
                packets.append(Packet(n * 4 + i, n, kind, "Flood" if flood else "Directed",
                                      -rng.randrange(65, 115), rng.randrange(-34, 36) / 4,
                                      dup, path if flood else None,
                                      transmitted=not dup and rng.random() < 0.45))
        prefixes = ("7C", "A3", "8B", "3F", "EA", "EA", "10", "22", "33")
        nodes = [Node(f"{prefixes[i]}{i+1:06X}", name, "Repeater" if i < 6 else "Companion",
                      now - ((now + i * 13) % (48 + i * 22)),
                      "Zero-hop history" if i % 3 == 0 else "RF advert", -77 - i, 4 - i)
                 for i, name in enumerate(("South Ridge", "East Tower", "Lake Relay", "Orchard",
                                           "Mill Hill", "Lookout", "Juniper", "Grove", "River"))]
        messages = []
        for i in range(now // 17 - 30, now // 17 + 1):
            route = ("7C", "A3", "8B", "3F", "EA")[:1 + i % 5]
            evidence = "unknown" if i % 9 == 0 else ("reported" if i % 4 == 0 else "path")
            messages.append(Message(str(i), i * 17, *CHATS[i % len(CHATS)],
                                    len(route) if evidence != "unknown" else None,
                                    route if evidence == "path" else None, i % 11 - 6.5, evidence))
        busy = [round(35 + 26 * math.sin(now / 5 + i), 1) for i in range(8)]
        host = {"board_model": "Radxa Cubie A7Z (simulated)", "cpu_busy_pct": sum(busy) / 8,
                "wifi_interface": "wlan0", "wifi_link": "associated", "wifi_ssid": "RidgeLab",
                "wifi_signal_dbm": -57 - now % 6,
                "wifi_rx_kib_s": 4.2, "wifi_tx_kib_s": 8.7, "wifi_errors_interval": 0,
                "wifi_drops_interval": 0, "wifi_frequency_mhz": 2437,
                "cpu_temp_c": 53 + busy[0] / 10, "mem_available_mib": 750 + int(busy[1]),
                "mem_total_mib": 1950, "disk_free_mib": 12132, "load_1m": 0.75,
                **{f"cpu{i}_busy_pct": v for i, v in enumerate(busy)},
                **{f"service_{s}": "active" for s in ("openhop_repeater", "g3_companion_serial",
                                                        "g3_meshcore_gui", "g3_llm")}}
        t = now - self.start + 4200
        def counters(s):
            return {"rx_count": s * 2, "forwarded_count": s // 2, "flood_dup_count": s // 3,
                    "mqtt_meshtexas_messages_10m": 1202, "mqtt_comchan_messages_10m": 1190,
                    "mqtt_coverage_minutes": 10,
                    "direct_dup_count": s // 8, "crc_error_count": s // 23, "uptime_seconds": s,
                    "router_queue_depth": s % 3, "noise_floor_dbm": -106.5, "radio_status": "ok",
                    "repeater_mode": "forward", "radio_type": "SX1262"}
        if self.last is None:
            self.monitor.update("stats", (counters(t-5), [], []), "", now-5, now-5)
        for key, data in (("host", host), ("archive", (packets, nodes, "")),
                          ("meshtexas", Receipt(now-1, now-2, 7194)),
                          ("comchan", Receipt(now-5, now-8, 7108)),
                          ("reach_meshtexas", Reach(6, 11, 12.43)),
                          ("reach_comchan", Reach(4, 8, 9.02)),
                          ("channels", (messages, messages[-1].ts, now-1)),
                          ("stats", (counters(t), [], []))):
            self.monitor.update(key, data, "", now, now)
        self.last = now
        return self.monitor.snapshot(now)
