import unittest
from unittest.mock import patch

from meshtop.config import Config
from meshtop.models import Message, Packet
from meshtop.monitor import CAPACITY, Live, Monitor, failure, rates


class TelemetryTests(unittest.TestCase):
    def test_counter_deltas_epoch_and_gaps(self):
        before = dict(uptime_seconds=10, rx_count=100, total_airtime_ms=1500,
                      total_rx_airtime_ms=2000, forward_latency_epoch=50,
                      forward_latency_count=5, forward_latency_sum_us=10000)
        after = before | dict(uptime_seconds=15, rx_count=110, total_airtime_ms=1550,
                              total_rx_airtime_ms=2100, forward_latency_count=7,
                              forward_latency_sum_us=13000)
        result = rates(before, after, 5)
        self.assertEqual(result["rx_count"], 120)
        self.assertEqual(result["tx_airtime_pct"], 1)
        self.assertEqual(result["rx_airtime_pct"], 2)
        self.assertEqual(result["forward_latency_ms"], 1.5)
        self.assertNotIn("forward_latency_ms",
                         rates(before, after | dict(forward_latency_epoch=51), 5))
        self.assertNotIn("forward_latency_ms", rates(before, before, 5))
        self.assertFalse(rates(before, after | dict(rx_count=2), 5))
        self.assertFalse(rates(before, after | dict(uptime_seconds=2), 5))
        self.assertFalse(rates(before, after, 20))
        self.assertFalse(rates(before, after, 0))

    def test_sources_are_never_summed(self):
        m = Monitor(["stats", "archive"])
        packet = Packet(1, 100, "Advert", "Flood")
        m.update("stats", ({"rx_count": 10}, [], [packet]), "", 100, 0)
        first = m.snapshot(100)
        self.assertIn("partial", first.warning)
        m.update("archive", ([packet], [], ""), "", 101, 1)
        current = m.snapshot(101)
        self.assertEqual(current.source, "archive")
        self.assertEqual(current.packets, (packet,))
        self.assertEqual(first.health["archive"].issue, "pending")
        m.update("stats", ({"rx_count": 11}, [], []), "", 105, 5)
        self.assertEqual(m.snapshot(105).rates["rx_count"], 12)
        m.update("archive", None, "denied", 106, 6)
        self.assertEqual(m.snapshot(106).source, "stats")
        self.assertIn("STALE", m.snapshot(121).warning)
        self.assertFalse(m.snapshot(121).rates)
        self.assertFalse(m.snapshot(1001).packets)

    def test_capacity_skip_rotation_and_changed_row(self):
        m = Monitor(["archive"])
        batch = [Packet(i, 5000, "ACK", "Flood") for i in range(CAPACITY + 1)]
        m.update("archive", (batch, [], ""), "", 5000, 1)
        self.assertEqual(len(m.snapshot(5000).packets), CAPACITY)
        self.assertIn("capped", m.snapshot(5000).warning)
        m.update("archive", ([Packet(0, 5001, "Path", "Directed")], [], "skipped 3 archive IDs"),
                 "", 5001, 2)
        self.assertIn("skipped", m.snapshot(5001).warning)
        self.assertEqual(m.snapshot(5001).packets[0].kind, "Path")
        m.update("archive", ([], [], "archive reset"), "", 5002, 3)
        self.assertEqual(m.snapshot(5002).packets, ())

    def test_no_channel_data_after_loss_of_access(self):
        m = Monitor(["channels"])
        m.update("channels", [Message("1", 1, "Public", "A", "hello")], "", 1, 1)
        self.assertEqual(len(m.snapshot(1).messages), 1)
        m.update("channels", None, "permission denied", 2, 2)
        self.assertFalse(m.snapshot(2).messages)

    def test_failed_source_does_not_stop_successful_worker(self):
        def blocked():
            raise OSError("server included a secret")
        with patch("meshtop.monitor.sources", return_value={
            "stats": blocked, "host": lambda: {"cpu_temp_c": 48}
        }):
            with Live(Config()) as live:
                s = live.sample(wait=True)
        self.assertEqual(s.host["cpu_temp_c"], 48)
        self.assertEqual(s.health["stats"].issue, "unavailable")
        self.assertNotIn("secret", repr(s))
        self.assertEqual(failure(OSError("stats HTTP 403")), "stats HTTP 403")
