import unittest
from dataclasses import replace

from meshtop.models import Message, Packet
from meshtop.monitor import Monitor, Snapshot, Status
from meshtop.reach import Reach
from meshtop.view import View


class OperatorFlow(unittest.TestCase):
    def setUp(self):
        self.view = View("test", False, ("Public", "#public"), 6)
        self.data = Snapshot(100000, messages=(
            Message("1", 99999, "Public", "Two", "old path", 2, ("12", "34"), -3, "path"),
            Message("2", 99980, "Public", "Two", "same path", 2, ("12", "34"), 5, "path"),
            Message("3", 99960, "Public", "Two", "different path", 4, None, -2, "reported"),
            Message("4", 99990, "#public", "Two", "other channel", 5, None, -7, "reported"),
            Message("5", 99985, "#public", "", "unnamed"),
            Message("6", 99975, "Public", "Other", "no path"),
            Message("7", 1000, "Public", "Past", "older than 24 hours"),
        ))

    def press(self, keys):
        for key in keys:
            self.view.key(key, self.data, 24)

    def rows(self):
        return self.view.table(self.data).rows

    def test_names_channels_and_windows(self):
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(self.rows()[0].cells, ("Two", "Public", 3, 3, 2, 4, 1, 1, 2, -3))
        self.press("p")
        self.assertEqual(self.rows()[0].cells[1], "#public")
        self.assertIsNone(self.rows()[-1].cells[5])
        self.press("a")
        self.assertEqual(self.rows()[0].cells[7], 1)
        self.press("ww")
        self.assertEqual(len(self.rows()), 4)
        self.press("c")
        self.assertTrue(all(r.cells[1] == "Public" for r in self.rows()))
        self.press("wc")
        self.assertEqual(len(self.rows()), 1)

    def test_drill_to_post_returns_to_filtered_selected_channel(self):
        self.press("8/public\n")
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(self.rows()[0].cells, ("Public", 2, 4, 3, 2, 4, 1, 1))
        self.press("\n")
        self.assertEqual(self.view.tab, 6)
        self.assertEqual(len(self.rows()), 2)
        self.press("\n")
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(self.view.tab, 3)
        self.press("\n")
        self.assertIn("12 > 34", self.view.detail.detail)
        self.press("\x1b\x1b\x1b")
        self.assertEqual(self.view.tab, 7)
        self.assertEqual(self.view.query, "public")
        self.assertEqual(self.view.selected, self.rows()[0].key)

    def test_evidence_counts_posts_and_excludes_unnamed_only_on_senders(self):
        # Two posts include the same path. The row correctly lists one distinct path.
        self.assertIn("4/5 hop counts  2 with paths", self.view.table(self.data).caption)
        self.assertEqual(self.rows()[0].cells[6], 1)
        self.press("8")
        self.assertIn("4/6 hop counts  2 with paths", self.view.table(self.data).caption)
        self.assertNotIn("0/0 hop", self.view.table(Snapshot(100)).caption)

    def test_cap_and_name_truncation_visible_on_small_terminals(self):
        sample = self.data.messages[0]
        self.data = replace(self.data, messages=tuple(
            replace(sample, id=str(i), sender="An unusually long name", ts=sample.ts-i)
            for i in range(250)))
        lines = self.view.frame(self.data, 66, 15)
        self.assertIn("6h capped", lines[5][1])
        self.assertIn("250 with paths", lines[5][1])
        self.assertIn("~", lines[7][1])
        self.data = replace(self.data, now=self.data.now + 21500)
        self.assertNotIn("capped", self.view.table(self.data).caption)

    def test_failed_or_stale_reach_hides_estimates(self):
        d = replace(self.data, reach={"meshtexas": Reach(11, 6, 42.076)},
                    health={"reach_meshtexas": Status(99999, "")})
        self.press("8")
        self.assertIn("42.08 km", self.view.frame(d, 80, 24)[5][1])
        old = replace(d, now=102000)
        self.assertIn("STALE", self.view.frame(old, 80, 24)[5][1])
        self.assertNotIn("42.08", self.view.frame(old, 80, 24)[5][1])

    def test_gui_backlog_warning_distinguishes_quiet_air(self):
        m = Monitor(["channels", "archive"])
        m.update("channels", ([], 10, 50), "", 999, 1)
        self.assertFalse(m.snapshot(1000).gui_lag)
        p = Packet(1, 995, "Advert", "Flood")
        m.update("archive", ([p], [], ""), "", 999, 2)
        self.assertTrue(m.snapshot(1000).gui_lag)
        self.assertIn("GUI RX idle", self.view.frame(m.snapshot(1000), 80, 24)[-2][1])
        m.update("channels", ([], 10, 999), "", 1001, 3)
        self.assertFalse(m.snapshot(1001).gui_lag)

    def test_top_restores_filter_and_sort_and_pages_by_visible_rows(self):
        p = tuple(Packet(i, 99998, "Advert", "Flood", path=(f"{i:02X}",)) for i in range(40))
        self.data = replace(self.data, packets=p)
        self.press("1g/1B\ns")
        self.view.frame(self.data, 80, 24)
        self.press(["KEY_NPAGE"])
        self.assertEqual(self.view.index(self.rows()), 8)
        key = self.view.selected
        self.press("\n\x1b")
        self.assertEqual((self.view.selected, self.view.query, self.view.sort), (key, "1B", 2))

    def test_compact_and_wide_views(self):
        for w in (66, 80, 100, 150):
            for tab in ("7", "8"):
                self.press(tab)
                lines = self.view.frame(self.data, w, 15)
                self.assertEqual(len(lines), 15)
                self.assertTrue(all(len(line) == w for _, line in lines))
                self.assertIn("q quit", lines[-1][1])
                self.assertTrue(any(">" in line for _, line in lines))
