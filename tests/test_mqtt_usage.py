import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meshtop.mqtt_usage import read_usage


END = 1_800_000_000


@patch("meshtop.mqtt_usage.time.time", return_value=END + 59.95)
class UsageTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "data?#.db"

    def database(self):
        db = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(db.close)
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE network_usage_names(kind, source, name, PRIMARY KEY(kind,source));
            CREATE TABLE network_usage(kind, source, bucket, messages,
                                       PRIMARY KEY(kind,source,bucket));
            INSERT INTO network_usage_names VALUES
                ('mqtt','a','MeshTexas'), ('mqtt','b','cOmChAn'),
                ('mqtt','c','Comchan backup'), ('mqtt','d','MeshTexas '),
                ('interface','a','MeshTexas');
        """)
        return db

    def test_finished_minutes_and_explicit_coverage(self, _):
        db = self.database()
        db.execute("CREATE TABLE network_usage_coverage(bucket INTEGER PRIMARY KEY)")
        db.executemany("INSERT INTO network_usage_coverage VALUES(?)",
                       [(END-d,) for d in (0, 60, 180, 600, 660)])
        db.executemany("INSERT INTO network_usage VALUES(?,?,?,?)", [
            ("mqtt", "a", END - 660, 900),
            ("mqtt", "a", END - 600, 4),
            ("mqtt", "a", END - 180, 5),
            ("mqtt", "a", END - 60, 0),
            ("mqtt", "b", END - 60, 10),
            ("mqtt", "b", END, 900),
            ("mqtt", "c", END - 60, 900),
            ("mqtt", "d", END - 60, 900),
            ("interface", "a", END - 60, 900),
        ])
        self.assertEqual(read_usage(self.path), {
            "mqtt_meshtexas_messages_10m": 9,
            "mqtt_meshtexas_last_bucket": END - 180,
            "mqtt_comchan_messages_10m": 10,
            "mqtt_comchan_last_bucket": END - 60,
            "mqtt_coverage_minutes": 3,
        })

    def test_unknown_is_distinct_from_recorded_zero(self, _):
        db = self.database()
        db.execute("INSERT INTO network_usage VALUES('mqtt','a',?,0)", (END - 60,))
        self.assertEqual(read_usage(self.path), {"mqtt_meshtexas_messages_10m": 0})
        db.execute("INSERT INTO network_usage VALUES('mqtt','b',?,-1)", (END - 60,))
        self.assertEqual(read_usage(self.path), {"mqtt_meshtexas_messages_10m": 0})

    def test_missing_or_unsupported_schema(self, _):
        self.assertEqual(read_usage(self.path), {})
        self.assertFalse(self.path.exists())
        self.path.touch()
        self.assertEqual(read_usage(self.path), {})
