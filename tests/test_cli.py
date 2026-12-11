from contextlib import redirect_stdout
import io
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from meshtop.cli import main
from meshtop.config import load, user_config


class CommandLine(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "config.toml"

    def run_cli(self, *args):
        with redirect_stdout(io.StringIO()) as stdout:
            result = main(list(args))
        return result, stdout.getvalue()

    def test_defaults_and_settings(self):
        self.assertEqual(load(None).channels, ())
        cfg = load(Path(__file__).resolve().parents[1] / "config.example.toml")
        self.assertEqual(cfg.channels, ())
        self.assertFalse(cfg.mqtt_observer_id)
        for item in ('port = true', 'port = 99999', 'stats = "pilot"', 'enabled = 1',
                     'channels = ["any"]', 'channels = ["#public", 1]', 'token_file = ""'):
            self.path.write_text(item)
            with self.subTest(item=item), self.assertRaises(ValueError):
                load(self.path)

    def test_demo_runs_without_collectors(self):
        with patch("meshtop.cli.Live", side_effect=AssertionError), \
                patch("meshtop.cli.user_config", side_effect=AssertionError):
            result, text = self.run_cli("--demo", "--snapshot", "--view", "g3")
        self.assertEqual(result, 0)
        self.assertIn("DEMO", text)
        self.assertIn("Radxa", text)

    def test_standard_config_precedence_and_legacy_profile(self):
        legacy = self.root / ".config/mesh-tui/config.toml"
        current = self.root / ".config/meshtop/config.toml"
        xdg = self.root / "xdg/meshtop/config.toml"
        with patch.dict(os.environ, HOME=str(self.root), XDG_CONFIG_HOME=""):
            self.assertIsNone(user_config())
            for file in (legacy, current):
                file.parent.mkdir(parents=True)
                file.write_text('station="Hill"\nstats="off"\narchive=""\nhost=false')
                self.assertEqual(user_config(), file)
            self.assertIn("Hill", self.run_cli("--check")[1])
            current.write_text("bad = [")
            self.assertEqual(user_config(), current)
            os.environ["XDG_CONFIG_HOME"] = str(self.root / "xdg")
            xdg.parent.mkdir(parents=True)
            xdg.touch()
            self.assertEqual(user_config(), xdg)

    def test_senders_and_reach_live_archive_views(self):
        self.path.write_text('stats="off"\nhost=false\narchive=""\n'
                             'messages="inbox.json"\nchannels=["Public"]')
        post = dict(channel=0, channel_name="Public", sender="Visitor", direction="in",
                    timestamp_utc=datetime.now(timezone.utc).isoformat(), text="example", path_len=5)
        (self.root / "inbox.json").write_text(json.dumps(dict(
            version=1, address="/run/g3-companion/serial",
            messages=[post, dict(post, sender="PrivateSender", channel=None)])))
        for view, heading in (("senders", "[7 Senders]"), ("reach", "[8 Reach]")):
            result, text = self.run_cli("--config", str(self.path), "--view", view, "--snapshot")
            self.assertEqual(result, 0)
            self.assertIn(heading, text)
            self.assertIn("1/1 hop counts", text)
            self.assertIn("Public", text)
            self.assertEqual("Visitor" in text, view == "senders")
            self.assertNotIn("PrivateSender", text)
            self.assertNotIn("example", text)

    def test_real_file_readers_from_an_independent_directory(self):
        self.path.write_text('stats="off"\nhost=false\narchive="radio.db"\n'
                            'messages="chat.json"\nchannels=["Public"]')
        args = ("--config", str(self.path))
        result, text = self.run_cli(*args, "--check")
        self.assertEqual(result, 1)
        self.assertIn("file missing", text)
        db = self.root / "radio.db"
        conn = sqlite3.connect(db)
        try:
            conn.execute("CREATE TABLE packets(id INTEGER PRIMARY KEY, timestamp, type, route, rssi)")
            conn.execute("INSERT INTO packets VALUES(1,?,5,1,-91)", (time.time()-1,))
            conn.commit()
        finally:
            conn.close()
        archive = self.root / "chat.json"
        msg = dict(channel=0, channel_name="Public", text="example post", sender="Visitor",
                   timestamp_utc=datetime.now(timezone.utc).isoformat(), direction="in")
        archive.write_text(json.dumps(dict(
            version=1, address="/run/g3-companion/serial",
            messages=[msg, dict(msg, channel=None, text="private post")],
        )))
        before = db.read_bytes(), archive.read_bytes()
        result, text = self.run_cli(*args, "--check")
        self.assertEqual(result, 0)
        self.assertIn("packets 1", text)
        self.assertNotIn("example post", text)
        self.assertIn("Channel / Flood", self.run_cli(*args, "--snapshot")[1])
        result, text = self.run_cli(*args, "--snapshot", "--view", "channels")
        self.assertIn("example post", text)
        self.assertNotIn("private post", text)
        self.assertEqual(before, (db.read_bytes(), archive.read_bytes()))
