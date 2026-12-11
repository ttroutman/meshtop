import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from meshtop.config import Config
from meshtop.monitor import Monitor, Snapshot, Status, sources
from meshtop.mqtt import BROKERS, Receipt, delivery, observe
from meshtop.view import View, health, metrics, network


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.m = Monitor(["meshtexas", "comchan", "host"])
        self.view = View("Station", False, ())
        self.id = "ab" * 32

    def test_config_does_not_enable_external_polls_by_default(self):
        self.assertNotIn("comchan", sources(Config()))
        self.assertIn("meshtexas", sources(Config(mqtt_observer_id=self.id)))
        with self.assertRaises(ValueError):
            observe(BROKERS[0], "/unexpected")

    @patch("meshtop.mqtt.http.client.HTTPSConnection")
    def test_fixed_destinations_and_minimal_projection(self, connect):
        conn = connect.return_value
        response = conn.getresponse.return_value
        response.status = 200
        obj = {"id": self.id.upper(), "last_seen": "2025-01-01T00:00:01Z",
               "last_packet_at": "2025-01-01T00:00:00Z", "packetsLastHour": 0,
               "other": "never retained"}
        response.read.return_value = json.dumps(obj).encode()
        result = observe(BROKERS[0], self.id)
        self.assertEqual(result, Receipt(1735689601, 1735689600, 0))
        connect.assert_called_once_with("analyzer.meshtexas.org", timeout=3)
        self.assertEqual(conn.request.call_args.args, ("GET", "/api/observers/" + self.id.upper()))
        conn.close.assert_called_once()
        response.read.return_value = json.dumps(obj | {"id": "wrong"}).encode()
        with self.assertRaises(ValueError):
            observe(BROKERS[0], self.id)
        response.status = 302
        with self.assertRaises(OSError):
            observe(BROKERS[0], self.id)

    def test_independent_delivery_states_and_stale_poll(self):
        self.m.update("meshtexas", Receipt(990, 980, 9), "", 1000, 1)
        self.m.update("comchan", Receipt(920, 500, 1), "", 1000, 1)
        good = self.m.snapshot(1001)
        self.assertEqual([delivery(good, b) for b in BROKERS], ["FRESH", "QUIET"])
        self.m.update("comchan", Receipt(150, 100, 0), "", 1010, 2)
        self.assertEqual(delivery(self.m.snapshot(1011), BROKERS[1]), "STALE")
        self.m.update("meshtexas", None, "timeout", 1020, 3)
        self.assertEqual(delivery(self.m.snapshot(1020), BROKERS[0]), "UNKNOWN")
        self.assertEqual(delivery(good, BROKERS[0]), "FRESH")
        self.assertEqual(delivery(self.m.snapshot(1220), BROKERS[1]), "UNKNOWN")

    def test_link_and_delivery_fit_with_packet_table(self):
        sample = dict(wifi_interface="wlan0", wifi_link="up", wifi_ssid="TestNet",
                      wifi_signal_dbm=-63, wifi_rx_kib_s=2, wifi_tx_kib_s=3)
        self.m.update("host", sample, "", 1000, 1)
        self.m.update("meshtexas", Receipt(990, 980, 9), "", 1000, 1)
        snap = self.m.snapshot(1000)
        for width, height in ((66,15), (80,24), (115,32)):
            lines = [s for _, s in self.view.frame(snap, width, height)]
            self.assertEqual(len(lines), height)
            self.assertIn("TestNet", lines[4])
            self.assertIn("-63 dBm", lines[4])
            self.assertIn("mqtt.meshtexas.org:443", lines[5])
            self.assertIn("FRESH", lines[5])
            self.assertIn("obs.comchan.net:443", lines[6])
            self.assertIn("Group", lines[8])
        for change, label in ((dict(wifi_signal_dbm=-82), "WEAK"),
                              (dict(wifi_link="down"), "DOWN"),
                              (dict(wifi_errors_interval=3), "ERRORS"),
                              (dict(wifi_drops_interval=2), "DROPS")):
            frame = self.view.frame(replace(snap, host=sample | change), 80, 24)
            self.assertIn(label, frame[4][1])

    def test_radio_mode_queue_airtime_and_optional_crc(self):
        now = 1000
        snap = Snapshot(now, health={"stats": Status(now, ""), "host": Status(now, "")},
                        host=dict(cpu_busy_pct=25.4, cpu_temp_c=58.2, mem_available_mib=890),
                        stats=dict(radio_status="ok", repeater_mode="listen", router_queue_depth=2,
                                   noise_floor_dbm=-106.5, rx_count=121, forwarded_count=4),
                        rates=dict(rx_count=22.2, forwarded_count=0.0, dropped_count=1.0,
                                   tx_airtime_pct=0.0, rx_airtime_pct=12.5))
        for width in (66, 80, 100, 132):
            board, station = metrics(snap, width)
            self.assertLess(max(len(board), len(station)), width)
            self.assertIn("OK LISTEN", board)
            self.assertIn("Q 2", station)
            self.assertIn("Drop 1.0", station)
            self.assertNotIn("CRC", station)
            if width >= 80:
                self.assertIn("TX air 0.0%", station)
                self.assertIn("RX air 12.5%", station)
        with_crc = replace(snap, rates=snap.rates | {"crc_error_count": 0.0})
        self.assertIn("CRC 0.0", metrics(with_crc, 80)[1])

    def test_boot_and_first_sample_explain_missing_rates(self):
        snap = Snapshot(1000, health={"stats": Status(None, "stats HTTP 401"), "host": Status(999, "")},
                        host={"service_mesh_edge_command_boot": "activating / 0 restarts"})
        self.assertIn("edge boot activating", metrics(snap, 66)[1])
        self.assertNotIn("edge boot", metrics(replace(snap, now=1010), 66)[1])
        fresh = replace(snap, stats={"rx_count": 23, "router_queue_depth": 1},
                        health={"stats": Status(1000, "")})
        line = metrics(fresh, 66)[1]
        self.assertIn("needs two samples", line)
        self.assertIn("RX total 23", line)
        self.assertIn("Q 1", line)

    def test_stale_inputs_do_not_look_current(self):
        snap = Snapshot(1000, health={"stats": Status(999, "timeout"), "host": Status(994, ""),
                                      "meshtexas": Status(999, "timeout")},
                        host=dict(cpu_busy_pct=25.4, wifi_signal_dbm=-77, wifi_ssid="Cached"),
                        stats=dict(radio_status="ok", repeater_mode="forward", noise_floor_dbm=-106.5,
                                   mqtt_meshtexas_messages_10m=444),
                        rates=dict(rx_count=22.2), mqtt={"meshtexas": Receipt(999, 997, 731)})
        header = " ".join(metrics(snap, 128))
        self.assertIn("Host STALE", header)
        self.assertIn("Stats STALE", header)
        rows = [line for line, _ in network(snap, 128)]
        self.assertIn("Wi-Fi STALE", rows[0])
        self.assertIn("UNKNOWN", rows[1])
        for token in ("25.4", "FORWARD", "-106.5", "22.2", "Cached", "-77", "444", "731"):
            self.assertNotIn(token, header + " ".join(rows))

    def test_width_aware_wifi_fields_and_status_priority(self):
        host = dict(wifi_interface="wlx0242649100", wifi_link="up",
                    wifi_ssid="A very long human-readable SSID", wifi_rx_kib_s=121.3,
                    wifi_tx_kib_s=117.9, wifi_signal_dbm=-61, wifi_drops_interval=70,
                    wifi_errors_interval=0)
        snap = Snapshot(1000, health={"host": Status(999, ""), "stats": Status(950, "stats HTTP 403"),
                                      "archive": Status(992, "permission denied"),
                                      "channels": Status(999, "permission denied"),
                                      "reach_meshtexas": Status(), "reach_comchan": Status()}, host=host)
        for width in range(66, 133):
            rows = [line for line, _ in network(snap, width)]
            self.assertEqual(len(rows), 3)
            self.assertTrue(all(len(line) <= width for line in rows))
            self.assertIn("drop 70", rows[0])
            self.assertIn("wlx0242649100", rows[0])
            if width >= 100:
                self.assertIn("TX 117.9 KiB/s", rows[0])
        status = health(snap, 65)
        self.assertTrue(status.startswith("stats HTTP 403"))
        self.assertIn("channels denied", status)
        self.assertNotIn("reach_", health(snap, 200))
        self.assertIn("more on 6", health(snap, 32))
