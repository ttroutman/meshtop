import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from meshtop.mqtt import BROKERS, Broker
from meshtop.reach import Reach, read_reach


STATION = "ab" * 32
OTHER = "cd" * 32
NOW = 1800000000


def iso(age):
    return datetime.fromtimestamp(NOW - age, timezone.utc).isoformat()


class ReachTest(unittest.TestCase):
    def setUp(self):
        clock = patch("meshtop.reach.time.time", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        patcher = patch("meshtop.reach.http.client.HTTPSConnection")
        self.connect = patcher.start()
        self.addCleanup(patcher.stop)
        self.conn = self.connect.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.data = {"node": {"pubkey": STATION}, "window": {"days": 1, "since": iso(86550)},
                     "direct_observers": [], "links": []}

    def read(self):
        self.response.read.return_value = json.dumps(self.data).encode()
        return read_reach(BROKERS[0], STATION.upper())

    def test_unique_external_observers_and_inferred_peers(self):
        direct = dict(pubkey=OTHER, count=8, distance_km=1.2, name="unneeded")
        link = dict(pubkey=OTHER, bidir=True, we_hear=2, they_hear=1, distance_km=92)
        self.data["direct_observers"] = [
            direct, dict(direct, pubkey=OTHER.upper()), dict(direct, pubkey=STATION, distance_km=40),
            dict(direct, pubkey="12"*32, distance_km=None), dict(direct, count=0, distance_km=8),
        ]
        self.data["links"] = [
            link, dict(link, pubkey=OTHER.upper()), dict(link, pubkey=STATION),
            dict(link, pubkey="34"*32, we_hear=0), dict(link, pubkey="12"*32, bidir=False),
        ]
        self.assertEqual(self.read(), Reach(2, 1, 1.2))
        self.connect.assert_called_once_with(BROKERS[0].analyzer, timeout=3)
        self.assertEqual(self.conn.request.call_args.args, ("GET", f"/api/nodes/{STATION}/reach?days=1"))
        self.conn.close.assert_called_once()
        self.data["direct_observers"].append(dict(direct, distance_km=40))
        self.assertEqual(self.read(), Reach(2, 1, None))

    def test_missing_and_empty_are_distinct(self):
        self.assertEqual(self.read(), Reach(0, 0, None))
        del self.data["links"]
        self.assertEqual(self.read(), Reach(0, None, None))
        del self.data["direct_observers"]
        with self.assertRaises(ValueError):
            self.read()

    def test_rejects_mismatched_or_stale_data(self):
        for window in ({"days": 7, "since": iso(86400)}, {"days": 1, "since": iso(87100)},
                       {"days": 1, "since": iso(600)}, {"days": 1, "since": "invalid"}):
            self.data["window"] = window
            with self.assertRaises(ValueError):
                self.read()
        self.data["window"] = {"days": 1, "since": iso(86400)}
        self.data["node"]["pubkey"] = OTHER
        with self.assertRaises(ValueError):
            self.read()

    def test_bounded_fixed_destination(self):
        with self.assertRaises(ValueError):
            read_reach(Broker("Broker", "", "other.invalid"), STATION)
        with self.assertRaises(ValueError):
            read_reach(BROKERS[1], "bad")
        self.connect.assert_not_called()
        self.response.status = 302
        with self.assertRaises(OSError):
            self.read()
        self.response.read.assert_not_called()
        self.response.status = 200
        self.data["unexpected"] = "x" * 262145
        with self.assertRaises(ValueError):
            self.read()
