"""Tests of scrat.calendar_md: the Markdown task calendar. Temp folders only."""
from datetime import date
from pathlib import Path
import tempfile
import unittest

from scrat import calendar_md as cal


class CalendarTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_orders_days_and_load_reads_back(self):
        path = self.folder / "2026-12.md"
        month = cal.MonthFile(path, "acme", "2026-12")
        month.add(cal.Task("t-0002", False, None, None, "app", "no day", None, path))
        month.add(cal.Task("t-0001", False, date(2026, 12, 14), "09:30", "app", "call", None, path))
        month.add(cal.Task("t-0003", True, date(2026, 12, 13), None, "web", "ship", date(2026, 12, 13), path))
        month.save()
        text = path.read_text(encoding="utf-8")
        self.assertLess(text.index("## 2026-12-13 Sun"), text.index("## 2026-12-14 Mon"))
        self.assertLess(text.index("## 2026-12-14 Mon"), text.index(cal.NO_DATE))
        self.assertIn("- [ ] 09:30 app: call `t-0001`", text)
        self.assertIn("- [x] web: ship `t-0003` done 2026-12-13", text)
        tasks, problems = cal.load(self.folder)
        self.assertEqual(problems, [])
        self.assertEqual(sorted(t.id for t in tasks), ["t-0001", "t-0002", "t-0003"])

    def test_save_keeps_free_text_and_replace(self):
        path = self.folder / "2026-12.md"
        path.write_text("---\ntitle: t\n---\n\n# t\n\n## 2026-12-14 Mon\n\nA note for the day.\n\n"
                        "- [ ] a: one `t-0001`\n", encoding="utf-8")
        month = cal.MonthFile(path, "acme", "2026-12")
        month.add(cal.Task("t-0002", False, date(2026, 12, 14), None, "a", "two", None, path))
        self.assertTrue(month.replace("t-0001", None))
        self.assertFalse(month.replace("t-9999", "x"))
        month.save()
        text = path.read_text(encoding="utf-8")
        self.assertIn("A note for the day.", text)
        self.assertNotIn("t-0001", text)
        self.assertIn("t-0002", text)

    def test_load_finds_problems(self):
        (self.folder / "2026-12.md").write_text(
            "---\ntitle: x\n---\n\n## 2026-12-14 Sun\n\n- [x] a: done with no date `t-0000`\n"
            "- [ ] a: twice `t-0000`\n- [ ] no repo here\n\n## No date\n\n## 2026-12-01 Tue\n", encoding="utf-8")
        (self.folder / "notes.md").write_text("x", encoding="utf-8")
        _, problems = cal.load(self.folder)
        text = "\n".join(problems)
        for words in ("weekday must be Mon", "a done task needs", "also in", "does not match", "date order",
                      "not YYYY-MM.md"):
            self.assertIn(words, text)

    def test_new_id_and_open_view(self):
        self.assertRegex(cal.new_id(["t-0000"]), r"^t-[0-9a-hjkmnp-tv-z]{4}$")
        today = date(2026, 12, 14)
        p = self.folder / "x.md"
        tasks = [cal.Task("t-0001", False, date(2026, 12, 10), None, "app", "late", None, p),
                 cal.Task("t-0002", False, today, None, "app", "now", None, p),
                 cal.Task("t-0003", False, None, None, "app", "some day", None, p),
                 cal.Task("t-0004", True, today, None, "app", "done", today, p),
                 cal.Task("t-0005", False, today, None, "web", "other", None, p)]
        (overdue, now, no_day), counts = cal.open_view(tasks, "app", today)
        self.assertEqual([t.id for t in overdue], ["t-0001"])
        self.assertEqual([t.id for t in now], ["t-0002"])
        self.assertEqual([t.id for t in no_day], ["t-0003"])
        self.assertEqual(counts, (0, 1))


if __name__ == "__main__":
    unittest.main()
