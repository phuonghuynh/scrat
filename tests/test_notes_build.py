"""Tests of `scrat notes build` (notes_build.py): a temp source repo with a nested docs repo and its board, a temp
notes repo; no network and no memory server (the index call is a stub)."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scrat import notes_build as nb
from scrat import notes_scan as ns

LONG = "Building, " + "a long status " * 12
BOARD = ("# Proposals board\n\n## Live, with open checks\n\n| Proposal | Live since | Review on | Open |\n"
         "| --- | --- | --- | --- |\n| [A live one](202612010900-live-one/proposal.md) (P1 done) | 2026-12-01 | "
         "2026-12-08 | x |\n\n## Designs, not built\n\n| Proposal | Status | Open |\n| --- | --- | --- |\n"
         f"| [A design](202612020900-a-design/proposal.md) | {LONG} | D1 |\n\n## On hold\n\nnone\n")
START = ("# App docs\n\n- [Architecture](reference/architecture/index.md)\n- [Board](proposals/index.md#top)\n"
         "- [Draft](draft.md)\n- [Outside](../../elsewhere.md)\n- [Web](https://example.com/page.md)\n")


def git(path, *args):
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


class NotesBuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(os.path.realpath(self.tmp.name))
        self.home, self.work = base / "home", base / "work"
        self.app = self.work / "w" / "app"
        self.docs = self.app / "docs"
        (self.docs / "proposals").mkdir(parents=True)
        (self.docs / "reference" / "architecture").mkdir(parents=True)
        git(self.app, "init", "-q")
        git(self.app, "remote", "add", "origin", "https://github.com/o/app.git")
        (self.app / "README.md").write_text("# App\n", encoding="utf-8")
        (self.app / ".gitignore").write_text("docs/\n", encoding="utf-8")
        git(self.app, "add", "README.md", ".gitignore")
        git(self.docs, "init", "-q")
        git(self.docs, "remote", "add", "origin", "git@github.com:o/app-docs.git")
        for rel, text in (("index.md", START), ("proposals/index.md", BOARD),
                          ("reference/architecture/index.md", "# Architecture\n"), ("draft.md", "# Draft\n")):
            (self.docs / rel).write_text(text, encoding="utf-8")
        git(self.docs, "add", "index.md", "proposals/index.md", "reference/architecture/index.md")  # draft: untracked
        (self.home / "knowledge" / "repos").mkdir(parents=True)
        self.cfg = {"work_root": str(self.work), "groups": {"w": "test"}, "orgs": {"test": {}},
                    "docs": {"app-docs": "w/app/docs"}}
        self.note = self.home / "knowledge" / "repos" / "github.com" / "o" / "app" / "index.md"
        self.indexed = []

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, apply=False, cfg=None, org=None):
        return nb.run(cfg or self.cfg, self.home, apply, org, index=lambda home, cfg: self.indexed.append(home))

    def test_a_new_index_note(self):
        text = self.build()
        self.assertIn("Notes build: 1 new index notes, 0 updates, 0 with no change.", text)
        self.assertIn("a new index note, 4 docs links, 2 board rows", text)
        self.assertFalse(self.note.exists())                              # a preview writes nothing
        self.assertEqual(self.indexed, [])
        self.build(apply=True)
        note = self.note.read_text(encoding="utf-8")
        self.assertIn("- `README.md`: https://github.com/o/app/blob/HEAD/README.md", note)
        self.assertIn("- `docs/index.md`: https://github.com/o/app-docs/blob/HEAD/index.md", note)
        self.assertIn("- `docs/reference/architecture/index.md`: https://github.com/o/app-docs/blob/HEAD/reference/"
                      "architecture/index.md", note)
        self.assertIn("- `docs/proposals/index.md`:", note)                # the anchor is dropped
        for left_out in ("draft.md", "elsewhere.md", "example.com"):        # untracked, outside, a web link
            self.assertNotIn(left_out, note)
        self.assertEqual(self.indexed, [self.home])

    def test_the_block(self):
        self.build(apply=True)
        note = self.note.read_text(encoding="utf-8")
        self.assertIn("Board: https://github.com/o/app-docs/blob/HEAD/proposals/index.md (made by", note)
        self.assertIn("- Live: [A live one](https://github.com/o/app-docs/blob/HEAD/proposals/202612010900-live-one/"
                      "proposal.md): live since 2026-12-01, review on 2026-12-08.", note)
        design = next(line for line in note.splitlines() if line.startswith("- Design: [A design]"))
        self.assertTrue(design.endswith("….") and len(design.split("): ", 1)[1]) <= nb.STATUS_LIMIT + 1)
        self.assertEqual(note.count(nb.START), 1)
        self.assertTrue(note.rstrip().endswith(nb.END))
        self.assertEqual(ns.report(self.cfg, self.home, (ns.boards(self.cfg), [])).count("| app | yes | 2 | 0 |"), 1)

    def test_an_existing_note_keeps_its_lines(self):
        self.note.parent.mkdir(parents=True)
        self.note.write_text("# Repository memory: github.com/o/app\n\n- a line by hand\n", encoding="utf-8")
        self.assertIn("the Proposals block, 2 board rows", self.build(apply=True))
        first = self.note.read_text(encoding="utf-8")
        self.assertTrue(first.startswith("# Repository memory: github.com/o/app\n\n- a line by hand\n\n" + nb.START))
        self.assertIn("1 with no change", self.build(apply=True))          # no change: no write, no index call
        self.assertEqual(len(self.indexed), 1)
        (self.docs / "proposals" / "index.md").write_text(BOARD.replace("A design", "A new name"), encoding="utf-8")
        self.note.write_text(first + "- a line after the block\n", encoding="utf-8")
        self.build(apply=True)
        second = self.note.read_text(encoding="utf-8")
        self.assertIn("[A new name]", second)
        self.assertNotIn("[A design]", second)
        self.assertIn("- a line by hand\n", second)
        self.assertTrue(second.endswith("- a line after the block\n"))
        self.assertEqual(second.count(nb.START), 1)

    def test_left_out(self):
        other = dict(self.cfg, orgs={"test": {"notes": False}})
        self.assertIn("0 new index notes, 0 updates, 0 with no change", self.build(cfg=other))
        self.assertIn("0 new index notes", self.build(org="another"))
        git(self.docs, "remote", "set-url", "origin", "https://gitlab.example.com/o/app-docs.git")
        self.assertIn("0 new index notes", self.build())                   # the board has no GitHub link

    def test_the_weekly_step(self):
        stub = lambda home, cfg: self.indexed.append(home)
        text, facts = nb.weekly_step(self.cfg, self.home, dry_run=True, index=stub)
        self.assertIn("Preview:", text)
        self.assertEqual((facts, self.note.exists()), ({"notes_changed": 1}, False))   # a dry run writes nothing
        text, facts = nb.weekly_step(self.cfg, self.home, index=stub)
        self.assertIn("Wrote:", text)
        self.assertEqual((facts, self.note.exists(), self.indexed), ({"notes_changed": 1}, True, [self.home]))
        from scrat import quality_weekly as qw
        line = qw.summary("2026-12-22", {"notes": "ok"}, facts, None).splitlines()[-1]
        self.assertIn("read the 1 index notes that notes build wrote, then scrat publish", line)
        self.assertEqual(nb.weekly_step(self.cfg, self.home, index=stub)[1], {"notes_changed": 0})

    def test_an_empty_board(self):
        (self.docs / "proposals" / "index.md").write_text("# Proposals board\n", encoding="utf-8")
        self.build(apply=True)
        self.assertIn("- No open proposals on the board.", self.note.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
