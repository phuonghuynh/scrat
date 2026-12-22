"""Tests of `scrat notes scan` (notes_scan.py): a temp work root with a repo, an org folder and a folder that is not
a repo, a temp docs board, a temp Claude Code memory folder and a temp import log. No network."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scrat import notes_scan as ns
from scrat import reads

BOARD = ("# Proposals board\n\n## Live, with open checks\n\n| Proposal | Live since | Review on | Open |\n"
         "| --- | --- | --- | --- |\n| [A live one](202612010900-live-one/proposal.md) | 2026-12-01 | 2026-12-08 | x |\n\n"
         "## Designs, not built\n\n| Proposal | Status | Open |\n| --- | --- | --- |\n"
         "| [A design](202612020900-a-design/proposal.md) | Design, 2026-12-02 | D1 |\n"
         "| [An old page](./2026-09-21-old-page.md) | Design | x |\n\n## On hold\n\n[issues](https://example.com)\n")
FAKE_KEY = "AKIA" + "Z" * 16                    # made at run time: no key-like literal in the source
FAKE_PASSWORD = "pass" + "word: " + "x" * 8


class NotesScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(os.path.realpath(self.tmp.name))
        self.user_home, self.home, self.claude = base / "user", base / "home", base / "claude"
        self.work = self.user_home / "work"
        self.app = self.work / "w" / "app"
        (self.app / "docs" / "proposals").mkdir(parents=True)
        subprocess.run(["git", "-C", str(self.app), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.app), "remote", "add", "origin", "https://github.com/o/app.git"],
                       check=True)
        (self.app / "docs" / "proposals" / "index.md").write_text(BOARD, encoding="utf-8")
        (self.work / "w" / "site").mkdir()                 # a folder of the group that is not a repo
        (self.work / "x" / "job").mkdir(parents=True)      # a group of another employer
        note = self.home / "knowledge" / "repos" / "github.com" / "o" / "app" / "index.md"
        note.parent.mkdir(parents=True)
        note.write_text("# Repository memory\n\n- 202612010900-live-one\n", encoding="utf-8")
        self.cfg = {"work_root": str(self.work), "groups": {"w": "test", "x": "other"},
                    "orgs": {"test": {}, "other": {"notes": False}}, "docs": {"app-docs": "w/app/docs"}}
        self.memory = {}
        for path, files in ((self.app, {"a.md": "a fact", "b.md": f"key {FAKE_KEY}"}),
                            (self.work / "w", {"org.md": "an org fact"}),
                            (self.work / "w" / "site", {"site.md": FAKE_PASSWORD}),
                            (self.work / "x" / "job", {"job.md": f"never read {FAKE_KEY}"}),
                            (base / "gone", {"old.md": "a folder that no longer exists"})):
            folder = self.claude / "projects" / ns.folder_form(path) / "memory"
            folder.mkdir(parents=True)
            (folder / "MEMORY.md").write_text("- index\n", encoding="utf-8")
            for name, text in files.items():
                (folder / name).write_text(text, encoding="utf-8")
            self.memory[path] = folder

    def tearDown(self):
        self.tmp.cleanup()

    def found(self):
        return ns.scan(self.cfg, self.home, self.claude, self.user_home)

    def log(self, *rows):
        file = self.home / "logs" / "notes" / "dev" / "2026-12.jsonl"
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("a", encoding="utf-8") as out:
            out.writelines(json.dumps(row) + "\n" for row in rows)

    def test_folder_form(self):
        self.assertEqual(ns.folder_form("/Users/me/work/acme/web-app"), "-Users-me-work-acme-web-app")
        self.assertEqual(ns.folder_form("C:\\Users\\me\\a.b"), "C--Users-me-a-b")

    def test_board_rows(self):
        rows = ns.proposal_rows(BOARD)
        self.assertEqual([(r.section, r.folder) for r in rows], [("Live", "202612010900-live-one"),
                                                                 ("Design", "202612020900-a-design"),
                                                                 ("Design", "2026-09-21-old-page")])
        boards, _ = self.found()
        self.assertEqual([(b.key, b.org, len(b.rows)) for b in boards], [("github.com/o/app", "test", 3)])

    def test_owners_of_the_memory_folders(self):
        _, folders = self.found()
        owners = {f.repo: (f.key, f.org, f.count) for f in folders}
        self.assertEqual(owners["app"], ("github.com/o/app", "test", 2))           # MEMORY.md is not counted
        self.assertEqual(owners["w (org folder)"], ("org/test", "test", 1))
        self.assertEqual(owners["site (no git repo)"], ("folder/w/site", "test", 1))  # D5: the org of its group
        self.assertEqual(owners["job (no git repo)"][1:], ("other", 1))
        self.assertIn((None, None), {(k, o) for k, o, _ in owners.values()})        # the folder that is gone

    def test_an_org_with_notes_false_is_never_read(self):
        _, folders = self.found()
        job = next(f for f in folders if f.org == "other")
        self.assertEqual((job.count, job.files), (1, []))                          # D7: the count only
        text = ns.report(self.cfg, self.home, self.found())
        self.assertIn("org other (its memory stays on this device, D7): job (no git repo) (1 files)", text)
        self.assertNotIn("job.md", text)

    def test_pattern_hits_give_the_kind_never_the_value(self):
        text = ns.report(self.cfg, self.home, self.found())
        self.assertIn("- app: b.md (AWS key ID)", text)
        self.assertIn("- site (no git repo): site.md (password line)", text)
        self.assertNotIn(FAKE_KEY, text)
        self.assertNotIn("x" * 8, text)

    def test_states_from_the_import_log(self):
        a = self.memory[self.app] / "a.md"
        self.log({"source": "github.com/o/app:a.md", "version": reads.version(a), "target": "t", "action": "write"})
        _, folders = self.found()
        app = next(f for f in folders if f.repo == "app")
        self.assertEqual({t.name: t.state for t in app.files}, {"a.md": "imported", "b.md": "new"})
        a.write_text("a fact, changed", encoding="utf-8")
        _, folders = self.found()
        app = next(f for f in folders if f.repo == "app")
        self.assertEqual({t.name: t.state for t in app.files}, {"a.md": "changed", "b.md": "new"})

    def test_report(self):
        text = ns.report(self.cfg, self.home, self.found())
        self.assertIn("Sources: 1 docs boards (3 board rows), 5 built-in memory folders (6 topic files), "
                      "1 repo index notes.", text)
        self.assertIn("| app | yes | 3 | 2 | 2 / 0 / 0 | 1 |", text)      # the index note names the live one only
        self.assertIn("| w (org folder) | – | 0 | 0 | 1 / 0 / 0 | 0 |", text)
        self.assertIn("| site (no git repo) | – | 0 | 0 | 1 / 0 / 0 | 1 |", text)
        self.assertNotIn("## Org other", text)
        self.assertIn("no repo and no org folder:", text)
        self.assertIn("Next: 0 repos with no index note; 2 board rows not in their index note; 4 memory files new or "
                      "changed; 2 files with pattern hits.", text)
        only = ns.report(self.cfg, self.home, self.found(), org="test")
        self.assertNotIn("## Not imported", only)

    def test_a_folder_left_out_by_notes_skip(self):
        cfg = dict(self.cfg, notes={"skip": ["w/site"]})
        _, folders = ns.scan(cfg, self.home, self.claude, self.user_home)
        site = next(f for f in folders if f.repo == "site (no git repo)")
        self.assertEqual((site.skipped, site.count, site.files), (True, 1, []))     # the count only, never read
        text = ns.report(cfg, self.home, ns.scan(cfg, self.home, self.claude, self.user_home))
        self.assertIn("- left out by `[notes] skip`: site (no git repo) (1 files)", text)
        self.assertNotIn("site.md", text)                                         # its pattern hit is not read

    def test_an_unmatched_folder_leaves_the_list_when_imported(self):
        gone = next(f for f in self.found()[1] if f.key is None)
        self.assertIn(f"- no repo and no org folder: {gone.folder} (1 of 1 files new or changed)",
                      ns.report(self.cfg, self.home, self.found()))
        self.log({"source": ns.source_id(gone, "old.md"), "version": gone.files[0].version, "action": "drop"})
        self.assertNotIn(gone.folder, ns.report(self.cfg, self.home, self.found()))

    def test_no_memory_folder(self):
        text = ns.report(self.cfg, self.home, ns.scan(self.cfg, self.home, self.claude / "none", self.user_home))
        self.assertIn("0 built-in memory folders (0 topic files)", text)
        self.assertIn("| app | yes | 3 | 2 | – | 0 |", text)


if __name__ == "__main__":
    unittest.main()
