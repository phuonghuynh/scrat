"""Tests of `scrat notes retire-plan` (notes_retire.py): a temp notes repo with notes, a temp docs repo with its
proposals, a temp recall log, quality log and freshness state. No network, no git."""
from datetime import date
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from scrat import notes_build
from scrat import notes_retire as nr
from scrat import reads

TODAY = date(2026, 12, 22)
NOTES = {
    "repos/github.com/o/old/index.md": "# Repository memory: github.com/o/old\n",
    "repos/github.com/o/app/index.md": ("# Repository memory: github.com/o/app\n\n"
                                        "- Basic Memory: `bm_read` in `main`: `o/hub.md` (the hub)\n"
                                        "- Basic Memory: `bm_read` in `main`: `repos/github.com/o/app/facts.md`\n\n"
                                        f"{notes_build.START}\n- Design: 202601010000-in-the-block.\n{notes_build.END}\n"),
    "o/hub.md": "# Hub\n\n## Summary\n\nThe hub. State on 2026-09-01.\n",
    "repos/github.com/o/app/facts.md": ("# Facts\n\n- From 202612010900-live-one and `2026-10-05-design.md`.\n"
                                        "- From 202611011200-old-plan.\n"),
    "o/fresh.md": "# Fresh\n\nAs of 2026-12-20, all good.\n",
    "o/other-docs.md": ("# Other\n\nSee https://github.com/o/other-docs/blob/HEAD/x.md and 202611011200-old-plan.\n"),
    "o/lonely.md": "# Lonely\n\nNo index links here.\n",
    "tasks/acme/2026-12.md": "# tasks, never a candidate (State on 2020-01-01)\n",
}


class RetirePlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(os.path.realpath(self.tmp.name))
        self.home, self.work = base / "home", base / "work"
        for rel, text in NOTES.items():
            file = self.home / "knowledge" / rel
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
        proposals = self.work / "w" / "app" / "docs" / "proposals"
        (proposals / "202612010900-live-one").mkdir(parents=True)
        (proposals / "2026-10-05-design.md").write_text("# Design\n", encoding="utf-8")
        (proposals / "index.md").write_text("# Proposals board\n", encoding="utf-8")
        self.cfg = {"work_root": str(self.work), "docs": {"app-docs": "w/app/docs"},
                    "notes": {"retired": ["github.com/o/old"]}}
        self.logs = self.home / "logs"
        self.env = mock.patch.dict(os.environ, {"SCRAT_LOG_DIR": str(self.logs / "recall"),
                                                 "SCRAT_STATE_DIR": str(base / "state")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def write(self, folder, name, *rows):
        file = self.logs / folder / "dev" / name
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("a", encoding="utf-8") as out:
            out.writelines(json.dumps(r) + "\n" for r in rows)

    def plan(self):
        candidates, first, count = nr.plan(self.cfg, self.home, TODAY)
        return {c.path: c for c in candidates}, first, count

    def test_the_kinds(self):
        found, first, count = self.plan()
        self.assertEqual(count, 7)                                            # the task copies are not notes
        self.assertEqual(found["repos/github.com/o/old/index.md"].kinds, ["retired repo"])
        self.assertEqual(found["o/hub.md"].kinds, ["status"])
        self.assertIn("latest status date 2026-09-01 (112 days)", found["o/hub.md"].evidence)
        self.assertTrue(found["o/hub.md"].hub)
        self.assertEqual(found["repos/github.com/o/app/facts.md"].evidence,
                         ["not in any proposals folder: 202611011200-old-plan"])  # the live ones exist
        for path in ("o/fresh.md", "o/other-docs.md", "repos/github.com/o/app/index.md", "o/lonely.md"):
            self.assertNotIn(path, found)          # recent status; a docs repo with no checkout; the block; unread off
        self.assertIsNone(first)

    def test_unread_waits_for_90_days_of_log(self):
        self.write("recall", "2026-12.jsonl", {"event": "start", "time": "2026-12-13T09:00:00", "notes": []})
        self.assertIn("Unread: off until 2027-03-13 (the recall log starts on 2026-12-13).",
                      nr.report(self.cfg, self.home, TODAY))
        self.write("recall", "2026-09.jsonl", {"event": "start", "time": "2026-09-01T09:00:00", "notes": []},
                   {"event": "read", "repo": "memory", "path": "o/fresh.md", "time": "2026-12-01T09:00:00"})
        found, first, _ = self.plan()
        self.assertEqual(first, "2026-09-01")
        self.assertEqual(found["o/lonely.md"].kinds, ["unread"])
        self.assertNotIn("o/fresh.md", found)                                # read in 90 days
        self.assertNotIn("unread", found["o/hub.md"].kinds)                   # an index note links it

    def test_verdicts_follow_the_fix_steps(self):
        self.write("recall", "2026-12.jsonl",
                   {"event": "verdict", "repo": "memory", "path": "o/fresh.md", "verdict": "stale",
                    "time": "2026-12-20T09:00:00", "reason": "old"},
                   {"event": "verdict", "repo": "memory", "path": "o/lonely.md", "verdict": "wrong",
                    "time": "2026-12-20T09:00:00"})
        self.write("quality", "2026.jsonl", {"event": "fix", "repo": "memory", "path": "o/fresh.md",
                                              "step": "accepted", "time": "2026-12-21T09:00:00"})
        found, _, _ = self.plan()
        self.assertNotIn("o/fresh.md", found)                                # the owner accepted a fix after it
        self.assertEqual(found["o/lonely.md"].evidence, ["1 wrong, last 2026-12-20"])
        self.assertEqual(found["o/lonely.md"].action(), "fix")

    def test_freshness_findings(self):
        state = Path(os.environ["SCRAT_STATE_DIR"]) / "recall" / "freshness.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"notes": {"o/fresh.md": {"findings": ["code path not found: `a/b.py`"]}}}))
        found, _, _ = self.plan()
        self.assertEqual(found["o/fresh.md"].kinds, ["finding"])

    def test_a_kept_note_stays_silent_until_it_changes(self):
        found, _, _ = self.plan()
        hub = found["o/hub.md"]
        file = self.home / "knowledge" / "o" / "hub.md"
        self.write("quality", "2026.jsonl", {"event": "fix", "repo": "memory", "path": "o/hub.md", "step": "kept",
                                              "after": reads.version(file), "evidence": hub.fingerprint(),
                                              "time": "2026-12-22T09:00:00"})
        self.assertNotIn("o/hub.md", self.plan()[0])
        file.write_text(file.read_text() + "One more line.\n", encoding="utf-8")
        self.assertIn("o/hub.md", self.plan()[0])                            # the note changed: it shows again

    def test_report(self):
        text = nr.report(self.cfg, self.home, TODAY)
        self.assertIn("7 notes checked: 3 candidates.", text)
        self.assertIn("| 1 | repos/github.com/o/old/index.md | retired repo | [notes] retired names github.com/o/old "
                      "| retire |", text)
        self.assertIn("| o/hub.md | status |", text)
        self.assertIn("| retire or trim (design hub: a new hub first) |", text)
        self.assertIn("Kinds: retired repo 1, status 1, gone proposal 1.", text)
        self.assertNotIn("No index links here", text)                       # no note text
        empty = dict(self.cfg, notes={})
        for rel in ("o/hub.md", "repos/github.com/o/app/facts.md"):
            (self.home / "knowledge" / rel).unlink()
        self.assertIn("No candidate", nr.report(empty, self.home, TODAY))


if __name__ == "__main__":
    unittest.main()
