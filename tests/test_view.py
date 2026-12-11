from dataclasses import replace
import unittest

from meshtop.demo import Demo
from meshtop.models import Message, Node, Packet
from meshtop.monitor import Snapshot
from meshtop.view import View, MIN_WIDTH, MIN_HEIGHT, fit


class Screens(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sample = Demo().sample()

    def setUp(self):
        self.v = View("Test", True, ("Public", "#public", "#local"))

    def press(self, keys):
        for key in keys:
            self.assertTrue(self.v.key(key, self.sample, 24))

    def test_all_sizes_tabs_sort_and_empty(self):
        for i in range(8):
            self.v.switch(i)
            for data in (self.sample, Snapshot(100)):
                for w, h in ((MIN_WIDTH, MIN_HEIGHT), (80, 24), (145, 42)):
                    frame = self.v.frame(data, w, h)
                    self.assertEqual(len(frame), h)
                    self.assertTrue(all(len(row) == w for _, row in frame))
            for _ in self.v.table(self.sample).columns:
                self.press("sr")
                self.v.frame(self.sample, 80, 24)
        self.assertIn("Need", self.v.frame(self.sample, 45, 8)[0][1])

    def test_filter_navigate_and_drill(self):
        self.press("/Advert\n")
        table = self.v.table(self.sample)
        self.assertEqual([r.key for r in table.rows], ["Advert / Flood"])
        self.press("\n")
        self.assertEqual(self.v.tab, 1)
        self.assertEqual(len(self.v.table(self.sample).rows), table.rows[0].cells[1])
        self.press("j\n")
        self.assertIn("Advert", self.v.detail.detail[0])
        self.press("\x1b\x1b")
        self.assertEqual(self.v.tab, 0)
        self.press("gw")
        self.assertEqual(self.v.group, 1)
        self.assertEqual(self.v.window, 900)

    def test_age_window_unknown_flags_and_hop_width(self):
        data = Snapshot(100, packets=(
            Packet(1, 99, "Advert", "Flood", path=("12",)),
            Packet(2, 98, "Advert", "Flood", path=("1234",)),
            Packet(3, 40, "Advert", "Flood", path=("12",)),
        ))
        row, = self.v.table(data).rows
        self.assertEqual(row.cells[1:4], (2, None, None))
        self.press("g")
        self.assertEqual({r.key for r in self.v.table(data).rows}, {"12 / 1B", "1234 / 2B"})

    def test_freeze_pinned_selection_and_channel_filter(self):
        self.press("4c")
        rows = self.v.table(self.sample).rows
        self.assertTrue(rows and all(row.cells[1] == "Public" for row in rows))
        self.press("j ")
        live = replace(self.sample, now=self.sample.now + 5, messages=())
        self.assertIn("FROZEN", self.v.frame(live, 80, 24)[0][1])
        self.assertEqual(self.v.selected, rows[1].key)
        self.press(" ")
        self.assertIsNone(self.v.frozen)
        self.press("c")
        self.assertTrue(all(row.cells[1] == "#public" for row in self.v.table(self.sample).rows))

    def test_history_is_not_current_session(self):
        self.press("3g")
        self.assertTrue(all(r.cells[3] == "Zero-hop history"
                            for r in self.v.table(self.sample).rows))
        self.press("5")
        table = self.v.table(self.sample)
        self.assertTrue(all(r.cells[2] != "Repeater" for r in table.rows))
        self.assertIn("Advertised", table.caption)

    def test_prefix_resolution_drill_and_filter(self):
        nodes = (Node("A1B2C3D4", "Long Ridge", "Repeater", 80, "RF advert"),
                 Node("A1DE1234", "Visitor", "Companion", 85, "Learned"))
        data = Snapshot(100, nodes=nodes, packets=(
            Packet(1, 99, "ACK", "Flood", path=("A1B2",)),
            Packet(2, 98, "ACK", "Flood", path=("A1",)),
            Packet(3, 97, "ACK", "Flood", path=("A1DE",)),
            Packet(4, 96, "ACK", "Flood", path=("990011", "A1B2C3")),
        ))
        self.v.key("g", data, 24)
        labels = {r.key: r.cells[0] for r in self.v.table(data).rows}
        self.assertEqual(labels["A1 / 1B"], "A1 / 1B ambiguous")
        self.assertEqual(labels["A1DE / 2B"], "A1DE / 2B")
        self.assertEqual(labels["A1B2 / 2B"], "A1B2 / 2B Long Ridge?")
        for key in "/ridge\n\n":
            self.v.key(key, data, 24)
        row, = self.v.table(data).rows
        self.assertIn("Long Ridge?   [A1B2C3D4]", " ".join(row.detail))
        self.assertEqual(row.key, "1")
        row, = self.v.table(replace(data, nodes=())).rows
        self.assertEqual(row.cells[3], "A1B2 / 2B")
        self.v.switch(1)
        rows = self.v.table(data).rows
        self.assertIn("Long Ridge [A1B2C3D4]", " ".join(rows[1].detail))
        self.assertNotIn("Visitor", " ".join(rows[1].detail))
        self.assertIn("A1B2C3 / 3B Long Ridge?", " ".join(rows[3].detail))
        self.assertIn("?", self.v.frame(data, 66, 24)[6][1])

    def test_guide_and_quick_help(self):
        self.press("?h")
        frame = self.v.frame(self.sample, 80, 24)
        self.assertIn("OPERATOR GUIDE", frame[2][1])
        self.press(["KEY_END"])
        self.v.frame(self.sample, 80, 24)
        self.assertGreater(self.v.scroll, 0)
        self.press(["KEY_HOME", "\x1b"])
        self.assertFalse(self.v.help)

    def test_untrusted_terminal_text(self):
        self.v.switch(3)
        bad = Message("1", 100, "Public", "X\n", "\033[2J\u202eA\t" + "界"*100)
        data = replace(self.sample, messages=(bad,))
        self.v.key("\n", data, 24)
        lines = "".join(line for _, line in self.v.frame(data, 80, 24))
        self.assertFalse(any(c in lines for c in "\033\u202e\n\t"))
        self.assertIn("界", lines)
        self.assertEqual(fit("界abc", 3), "界a")
