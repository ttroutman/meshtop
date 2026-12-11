import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from meshtop.channels import Channels, MAX_BYTES, MAX_MESSAGES


POST = {
    "channel": 2,
    "channel_name": "#local",
    "timestamp_utc": "2026-12-11T10:00:00Z",
    "sender": "Listener",
    "sender_pubkey": "hidden identity",
    "direction": "in",
    "text": "Hello",
}


class TestChannels(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "_run_g3-companion_serial_messages.json"
        self.reader = Channels(self.path, ("Public", "#local", "#public"))
        clock = patch("meshtop.channels.time.time")
        self.now = clock.start()
        self.addCleanup(clock.stop)
        self.now.return_value = datetime.fromisoformat(POST["timestamp_utc"]).timestamp()

    def write(self, rows, **changes):
        archive = dict(version=1, address="/run/g3-companion/serial", messages=rows)
        self.path.write_text(json.dumps(archive | changes), encoding="utf-8")

    def test_exact_names_only_and_no_dm_or_outbound(self):
        hidden = [
            {"channel": None},
            {"channel": False, "channel_name": "Public"},
            {"channel": 0},
            {"channel": 40},
            {"channel_name": "Public"},
            {"channel_name": "#Local"},
            {"channel_name": "#other"},
            {"direction": "out"},
            {"direction": None},
            {"timestamp_utc": "2026-12-11T10:00:00"},
        ]
        self.write([POST] + [POST | delta | {"text": "hidden"} for delta in hidden])
        result = self.reader.read()
        self.assertEqual([msg.text for msg in result], ["Hello"])
        self.assertNotIn("hidden", repr(result))
        self.write([POST | {"channel_name": "private"}])
        self.assertEqual(Channels(self.path, ("private",)).read(), [])

    def test_sort_dedup_controls_and_refresh(self):
        public = POST | dict(channel=0, channel_name="Public", text="A\x1b]B\x07")
        hashtag = POST | dict(channel_name="#public", timestamp_utc="2026-12-11T09:00:00Z")
        self.write([public, hashtag, hashtag, None, {}, {"channel_name": []}])
        result = self.reader.read()
        self.assertEqual([msg.channel for msg in result], ["#public", "Public"])
        self.assertEqual(result[1].text, "A ]B")
        self.assertEqual(self.reader.read(), result)
        self.write([])
        self.assertEqual(self.reader.read(), [])

    def test_disabled_missing_and_wrong_source(self):
        self.assertEqual(Channels(self.path, ()).read(), [])
        with self.assertRaises(FileNotFoundError):
            self.reader.read()
        for changes in ({"version": 2}, {"address": "another"}, {"messages": {}}):
            self.write([POST], **changes)
            with self.assertRaises(ValueError):
                self.reader.read()
        self.path.write_text('{"private":', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "^Unreadable GUI archive$"):
            self.reader.read()

    def test_history_and_input_size_caps(self):
        self.write([POST | {"text": str(i)} for i in range(MAX_MESSAGES + 5)])
        self.assertEqual(len(self.reader.read()), MAX_MESSAGES)
        with self.path.open("wb") as stream:
            stream.truncate(MAX_BYTES + 1)
        with self.assertRaises(ValueError):
            self.reader.read()

    def test_relay_evidence(self):
        rows = [
            ({"path_hashes": ["aa31", "42Fd"], "path_len": 2}, (2, ("AA31", "42FD"), "path")),
            ({"path_hashes": ["ff"], "path_len": 0}, (1, ("FF",), "path")),
            ({"path_hashes": ["abcdef"]}, (1, ("ABCDEF",), "path")),
            ({"path_len": 63}, (63, None, "reported")),
            ({"path_len": 4, "path_hashes": []}, (4, None, "reported")),
            ({"path_len": 0, "path_hashes": []}, (None, None, "unknown")),
            ({"path_len": 1, "path_hashes": ["12", "34"]}, (None, None, "conflict")),
            ({"path_names": ["claimed"], "out_path_len": 2}, (None, None, "unknown")),
        ]
        self.write([POST | row | {"text": str(i)} for i, (row, _) in enumerate(rows)])
        saved = {m.text: (m.hops, m.path, m.evidence) for m in self.reader.read()}
        self.assertEqual(saved, {str(i): expected for i, (_, expected) in enumerate(rows)})

    def test_malformed_relay_metadata(self):
        bad = [{"path_len": n} for n in (-1, 64, 255, "2", True, 1.5)]
        bad += [{"path_hashes": path, "path_len": 2} for path in (
            ["AA", "1234"], ["xyz"], ["GG"], [1], [[]], "AB", {}, ["AA"] * 64
        )]
        self.write([POST | row | {"text": str(i)} for i, row in enumerate(bad)])
        saved = self.reader.read()
        self.assertEqual(len(saved), len(bad))
        self.assertEqual({(m.hops, m.path, m.evidence) for m in saved}, {(None, None, "invalid")})

    def test_snr_and_missing_sender(self):
        invalid = [True, "4", -65, 65, float("nan"), float("inf"), 0]
        rows = [POST | {"text": str(i), "snr": v} for i, v in enumerate(invalid)]
        rows += [POST | {"snr": -64, "sender": None}, POST | {"snr": 64, "sender": "unknown"}]
        self.write(rows)
        saved = self.reader.read()
        self.assertEqual(len(saved), len(rows))
        self.assertEqual({m.sender: m.snr for m in saved},
                         {"": -64, "unknown": 64, "Listener": None})

    def test_dedup_before_limit_and_reused_hash(self):
        newer = POST | {"timestamp_utc": "2026-12-11T10:00:05Z", "message_hash": "AB"}
        self.write([newer] * (MAX_MESSAGES + 10) + [POST | {"message_hash": "AB"}])
        self.assertEqual(len(self.reader.read()), 2)

    def test_future_skew_and_saved_at(self):
        self.assertIsNone(self.reader.saved_at)
        self.write([POST | {"timestamp_utc": "2026-12-11T10:00:31Z"}])
        self.assertEqual(self.reader.read(), [])
        modified = self.path.stat().st_mtime
        self.assertAlmostEqual(self.reader.saved_at, modified, places=5)
        self.now.return_value += 1
        self.assertEqual(len(self.reader.read()), 1)
        self.now.return_value -= 2
        self.assertEqual(self.reader.read(), [])
        self.path.write_text("broken", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.reader.read()
        self.assertAlmostEqual(self.reader.saved_at, modified, places=5)
