"""Tests of scrat notes retire and restore (notes_archive.py). A temp notes repo; no Docker: the index is a fake."""
from datetime import date
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from scrat import notes_archive as na
from scrat import notes_retire, recall_report, repo_map

DAY = date(2026, 12, 25)
FACTS = "---\ntitle: Facts\ntype: note\n---\n\n# Facts\n\n- old\n"
INDEX = ("# Index\n\n- `README.md`: https://github.com/o/app/blob/HEAD/README.md\n"
         "- Basic Memory: `bm_read` in `main`: `o/facts.md` (facts)\n- Basic Memory: `bm_read` in `main`: `o/hub.md`\n")


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        for rel, text in {"o/facts.md": FACTS, "repos/github.com/o/app/index.md": INDEX, "o/MEMORY.md": "- [Facts](facts.md)\n- [Hub](hub.md)\n",
                          "o/hub.md": "# Hub\n\n## Summary\n\nThe hub.\n", "o/new.md": "# New\n\nSee o/facts.md.\n"}.items():
            self.file(rel).parent.mkdir(parents=True, exist_ok=True)
            self.file(rel).write_text(text, encoding="utf-8")
        for patch in (mock.patch.dict(os.environ, {"SCRAT_LOG_DIR": str(self.home / "logs" / "recall"),
                                                   "SCRAT_STATE_DIR": str(self.home / "state")}),
                      mock.patch.object(repo_map, "ROOT", self.home), mock.patch.object(repo_map, "MAP", self.home / "none"),
                      mock.patch.object(repo_map, "LOCAL_MAP", self.home / "none")):
            patch.start()
            self.addCleanup(patch.stop)
        self.indexed = []

    def file(self, rel, area="knowledge"):
        return self.home / area / rel

    def tree(self):
        return {p.relative_to(self.home).as_posix(): p.read_text(encoding="utf-8") for p in self.home.rglob("*.md")}

    def retire(self, path="o/facts.md", reason="the app is gone", cfg=None, **options):
        return "\n".join(na.retire(cfg or {}, self.home, path, reason, today=DAY,
                                   index=lambda *a: self.indexed.append(a), **options))

    def test_retire_then_restore(self):
        before = self.tree()
        self.assertIn("Nothing was written", self.retire())
        self.assertEqual(self.tree(), before)
        out = self.retire(apply=True)
        self.assertIn("check them by hand: o/new.md", out)
        self.assertFalse(self.file("o/facts.md").exists())
        kept = self.file("o/facts.md", "archive").read_text(encoding="utf-8")
        self.assertIn('title: Facts\ntype: note\nretired: 2026-12-25\nretired_reason: "the app is gone"\n', kept)
        self.assertNotIn("facts", self.file("repos/github.com/o/app/index.md").read_text(encoding="utf-8"))
        self.assertEqual(self.file("o/MEMORY.md").read_text(encoding="utf-8"), "- [Hub](hub.md)\n")
        self.assertEqual(len(self.indexed), 1)
        self.assertNotIn("o/facts.md", notes_retire.notes(self.home))
        back = "\n".join(na.restore({}, self.home, "archive/o/facts.md", True, index=lambda *a: None))
        self.assertIn("repos/github.com/o/app/index.md: - Basic Memory: `bm_read` in `main`: `o/facts.md` (facts)", back)
        self.assertEqual(self.file("o/facts.md").read_text(encoding="utf-8"), FACTS)
        steps = [s for _, s in recall_report.fix_steps()[(recall_report.MEMORY, "o/facts.md")]]
        self.assertEqual(sorted(steps), ["restored", "retired"])

    def test_a_note_with_no_frontmatter_comes_back_the_same(self):
        text = self.file("o/new.md").read_text(encoding="utf-8")
        self.retire("o/new.md", apply=True)
        na.restore({}, self.home, "o/new.md", True, index=lambda *a: None)
        self.assertEqual(self.file("o/new.md").read_text(encoding="utf-8"), text)

    def test_a_hub_needs_a_new_hub(self):
        with self.assertRaisesRegex(SystemExit, "--new-hub"):
            self.retire("o/hub.md", apply=True)
        with self.assertRaisesRegex(SystemExit, "hub of an org"):
            self.retire("o/hub.md", cfg={"orgs": {"a": {"hub": "o/hub.md"}}}, new_hub="o/new.md")
        self.retire("o/hub.md", new_hub="o/new.md", apply=True)
        self.assertIn("`bm_read` in `main`: `o/new.md`", self.file("repos/github.com/o/app/index.md").read_text(encoding="utf-8"))

    def test_refusals(self):
        before = self.tree()
        for path, reason in (("../x.md", "r"), ("tasks/a/2026-12.md", "r"), ("o/none.md", "r"), ("o/facts.txt", "r"),
                             ("o/facts.md", " ")):
            with self.assertRaises(SystemExit, msg=path):
                self.retire(path, reason, apply=True)
        with self.assertRaises(SystemExit):
            na.restore({}, self.home, "o/facts.md", True)
        self.assertEqual(self.tree(), before)

    def test_a_stopped_index_does_not_undo_the_move(self):
        def broken(*args):
            raise OSError("no docker")
        out = na.retire({}, self.home, "o/facts.md", "gone", True, today=DAY, index=broken)
        self.assertIn("scrat memory index", "\n".join(out))
        self.assertTrue(self.file("o/facts.md", "archive").is_file())

    def test_a_kept_note_leaves_the_plan_until_its_evidence_changes(self):
        from scrat import reads
        self.file("o/new.md").write_text("# New\n\nAs of 2026-01-01.\n", encoding="utf-8")
        paths = lambda: [c.path for c in notes_retire.plan({}, self.home, DAY)[0]]
        self.assertEqual(paths(), ["o/new.md"])
        found = notes_retire.plan({}, self.home, DAY)[0][0]
        folder = self.home / "logs" / "quality" / "dev"
        folder.mkdir(parents=True)
        row = {"time": "2026-12-25T10:00:00", "event": "fix", "repo": "memory", "path": "o/new.md", "step": "kept",
               "after": reads.version(self.file("o/new.md")), "evidence": found.fingerprint()}
        (folder / "2026.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
        self.assertEqual(paths(), [])
        self.file("o/new.md").write_text("# New\n\nAs of 2026-01-02.\n", encoding="utf-8")
        self.assertEqual(paths(), ["o/new.md"])


if __name__ == "__main__":
    unittest.main()
