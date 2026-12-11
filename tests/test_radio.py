import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meshtop.radio import Archive, Stats

NOW = 1_800_000_000
KEY = "AB" * 32


class RadioTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        clock = patch("meshtop.radio.time.time", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)

    def test_archive_uses_received_metadata_and_keeps_direction_straight(self):
        path = self.folder / "archive?#.db"
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE packets(id INTEGER PRIMARY KEY,timestamp REAL,type,route,
                                 rssi,snr,is_duplicate,original_path,transmitted,raw_packet);
            CREATE TABLE adverts(pubkey,node_name,contact_type,is_repeater,route_type,
                                 zero_hop,last_seen,latitude,longitude);
        """)
        db.execute("INSERT INTO adverts VALUES(?,?,?,?,?,?,?,?,?)",
                   (KEY, "Rover\x1b", "Repeater", 1, 1, 1, NOW, 30, -96))
        db.executemany("INSERT INTO packets VALUES(NULL,?,?,?,?,?,?,?,?,?)", [
            (NOW-901, 4, 1, -80, 1, 0, None, 0, "1100"),
            (NOW, 4, 1, 0, 0, 0, None, 1, "1100"),
            (NOW, 4, 1, -90, 0, 0, None, 0, "1140secret"),
            (NOW, 5, 0, -93, -1, 0, '["aa","ff"]', 1, "private"),
            (NOW, 5, 1, -91, -2, 1, '["aa","bbaa"]', 0, "private"),
            (NOW, 9, 1, -92, 3, 0, '["ff"]', 0, "private"),
            (NOW, 2, 2, -92, 3, 0, '["ff"]', 0, "private"),
            (NOW, 4, 1, -80, 1, 0, "[]", 0, "1101"),
        ])
        db.commit()
        archive = Archive(path)
        packets, nodes, warning = archive.read()
        self.assertFalse(warning)
        self.assertEqual(len(packets), 6)
        self.assertEqual(packets[0].path, ())
        self.assertIsNone(packets[0].snr)
        self.assertEqual((packets[1].kind, packets[1].route, packets[1].path),
                         ("Channel", "Flood", ("AA", "FF")))
        self.assertTrue(packets[1].transmitted)
        self.assertTrue(packets[2].duplicate)
        self.assertTrue(all(p.path is None for p in packets[2:]))
        self.assertEqual(packets[4].route, "Directed")
        self.assertEqual((nodes[0].role, nodes[0].evidence), ("Repeater", "Zero-hop history"))
        self.assertEqual(nodes[0].name, "Rover")
        self.assertNotIn(KEY, repr(nodes))
        self.assertNotIn("secret", repr(packets))
        self.assertNotIn("private", repr(packets))
        self.assertEqual(archive.read()[0], [])
        db.execute("INSERT INTO packets VALUES(600,?,2,2,-50,2,0,NULL,0,NULL)", (NOW,))
        db.commit()
        packets, _, warning = archive.read()
        self.assertIn("skipped", warning)
        self.assertEqual([p.id for p in packets], [600])
        db.execute("DELETE FROM packets")
        db.commit()
        self.assertIn("reset", archive.read()[2])

    def test_missing_file_never_created_and_minimal_schema(self):
        path = self.folder / "missing.db"
        archive = Archive(path)
        with self.assertRaises(FileNotFoundError):
            archive.read()
        self.assertFalse(path.exists())
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        db.execute("CREATE TABLE packets(id INTEGER PRIMARY KEY,timestamp,rssi,type,route)")
        db.execute("INSERT INTO packets VALUES(1,?,-78,4,1)", (NOW,))
        db.commit()
        packets, nodes, _ = archive.read()
        self.assertFalse(nodes)
        self.assertIsNone(packets[0].transmitted)
        self.assertIsNone(packets[0].path)

    @patch("meshtop.radio.http.client.HTTPConnection")
    def test_ring_preserves_duplicate_receptions_and_excludes_secrets(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 200
        original = dict(timestamp=NOW, rssi=-77, type=5, route=1, transmitted=True,
                        original_path=["01"], payload="secret")
        copy = dict(original, is_duplicate=True)
        data = {
            "recent_packets": [dict(original, duplicates=[copy, copy]), dict(original, rssi=0)],
            "rx_count": 10, "crc_error_count": True, "noise_floor_dbm": 0,
            "config": {"secret": "secret", "radio": {"frequency": 910525000, "secret": "secret"}},
            "neighbors": {KEY: {"node_name": "chat", "contact_type": "Chat Node",
                                "route_type": 2, "zero_hop": True, "last_seen": NOW}},
        }
        response.read.return_value = json.dumps(data).encode()
        reader = Stats(8000, None, False)
        values, nodes, packets = reader.read()
        connection.assert_called_once_with("127.0.0.1", 8000, timeout=2)
        connection.return_value.request.assert_called_once_with("GET", "/api/stats", headers={})
        self.assertEqual(values, {"rx_count": 10, "frequency": 910525000})
        self.assertEqual((nodes[0].role, nodes[0].evidence), ("Companion", "Learned"))
        self.assertNotIn("secret", repr((values, nodes, packets)))
        self.assertEqual(len({p.id for p in packets}), 3)
        self.assertEqual(reader.read()[2], [])
        data["recent_packets"][0]["duplicates"].append(copy)
        response.read.return_value = json.dumps(data).encode()
        self.assertEqual(len(reader.read()[2]), 1)
        data["recent_packets"][0]["transmitted"] = False
        response.read.return_value = json.dumps(data).encode()
        updated, = reader.read()[2]
        self.assertEqual(updated.id, packets[0].id)
        self.assertFalse(updated.transmitted)

    @patch("meshtop.radio.http.client.HTTPConnection")
    def test_advert_cap_and_colliding_short_ids(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({
            "neighbors": {f"{n:064x}": {"last_seen": NOW-n} for n in range(550)}
        }).encode()
        nodes = Stats(8000, None, False).read()[1]
        self.assertEqual(len(nodes), 512)
        self.assertEqual(len({n.id for n in nodes}), 512)
        self.assertEqual(nodes[0].ts, NOW)

    @patch("meshtop.radio.http.client.HTTPConnection")
    def test_scoped_auth_and_redacted_errors(self, connection):
        with self.assertRaises(PermissionError):
            Stats(8000, None, True).read()
        connection.assert_not_called()
        path = self.folder / "key"
        path.write_text("secret\n")
        path.chmod(0o600)
        reader = Stats(8000, path, True)
        client = connection.return_value
        response = client.getresponse.return_value
        response.status, response.reason = 401, "secret"
        with self.assertRaisesRegex(OSError, "^stats HTTP 401$"):
            reader.read()
        client.request.assert_called_once_with("GET", "/api/companion/pilot_stats",
                                               headers={"X-API-Key": b"secret"})
        client.close.assert_called_once()
        response.read.assert_not_called()
        response.status = 200
        response.read.return_value = json.dumps({
            "forward_latency_count": 9, "forward_latency_sum_us": 900, "router_queue_depth": 0,
            "forward_latency_histogram": {"count": 9, "sum_us": 900, "epoch": 15},
        }).encode()
        self.assertEqual(reader.read()[0]["forward_latency_epoch"], 15)
        Stats(8000, path, False).read()
        client.request.assert_called_with("GET", "/api/stats", headers={"Authorization": b"Bearer secret"})
        path.chmod(0o604)
        with self.assertRaises(PermissionError):
            reader.read()
