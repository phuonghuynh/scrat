"""Tests of the memory pointer (notes_pointer.py): a temp work root with a repo and a worktree, an org folder, a temp
Claude Code memory folder, a temp notes repo with an import log. No network."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scrat import notes_import as ni
from scrat import notes_pointer as npt
from scrat import notes_scan as ns


def git(path, *args):
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   check=True, capture_output=True)


class NotesPointerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(os.path.realpath(self.tmp.name))
        self.home, self.claude, self.work = base / "home", base / "claude", base / "work"
        self.app = self.work / "w" / "app"
        self.app.mkdir(parents=True)
        git(self.app, "init", "-q")
        git(self.app, "remote", "add", "origin", "https://github.com/o/app.git")
        (self.app / "README.md").write_text("# App\n", encoding="utf-8")
        git(self.app, "add", "README.md")
        git(self.app, "commit", "-q", "-m", "first")
        self.tree = base / "app-tree"
        git(self.app, "worktree", "add", "-q", str(self.tree))
        self.cfg = {"work_root": str(self.work), "groups": {"w": "test"}, "orgs": {"test": {}}}
        for path, name in ((self.app, "fact.md"), (self.work / "w", "org.md")):
            folder = self.claude / "projects" / ns.folder_form(path) / "memory"
            folder.mkdir(parents=True)
            (folder / name).write_text("A fact.\n", encoding="utf-8")
        self.note = self.home / "knowledge" / "repos" / "github.com" / "o" / "app" / "facts.md"
        self.note.parent.mkdir(parents=True)
        self.note.write_text("---\ntitle: 'App facts'\n---\n\n# App facts\n", encoding="utf-8")
        self.target = self.home / "knowledge" / "repos" / "github.com" / "o" / "app" / "memory"

    def tearDown(self):
        self.tmp.cleanup()

    def run_point(self, apply=False):
        return npt.run(self.cfg, self.home, self.claude, apply)

    def import_app(self):
        ni.log(self.cfg, {"device": "dev"}, self.home, self.claude, ["github.com/o/app:fact.md"], "write",
               "repos/github.com/o/app/facts.md")

    def test_nothing_with_no_import_log(self):
        self.assertIn("nothing to point", self.run_point()[0])

    def test_a_folder_waits_for_its_first_round(self):
        self.import_app()
        lines = self.run_point()
        self.assertEqual(lines[0], "Notes pointer: 0 pointed, 2 to point, 1 not imported yet.")
        self.assertIn(f"- to point: {self.app} -> knowledge/repos/github.com/o/app/memory", lines)
        self.assertIn(f"- to point: {self.tree} -> knowledge/repos/github.com/o/app/memory", lines)   # the worktree
        self.assertIn("- not yet: w (org folder) (1 memory files, none imported): run /scrat-build-notes w "
                      "(org folder) first", lines)
        self.assertFalse((self.app / npt.SETTINGS).exists())                 # a preview writes nothing

    def test_apply_writes_the_pointer_and_keeps_other_keys(self):
        self.import_app()
        (self.app / ".claude").mkdir()
        (self.app / npt.SETTINGS).write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]}}), encoding="utf-8")
        lines = self.run_point(apply=True)
        self.assertEqual(lines[0], "Notes pointer: 2 pointed (2 new), 1 not imported yet.")
        data = json.loads((self.app / npt.SETTINGS).read_text(encoding="utf-8"))
        self.assertEqual(data, {"permissions": {"allow": ["Bash(ls)"]}, "autoMemoryDirectory": self.target.as_posix()})
        self.assertEqual(json.loads((self.tree / npt.SETTINGS).read_text())["autoMemoryDirectory"],
                         self.target.as_posix())
        seed = (self.target / "MEMORY.md").read_text(encoding="utf-8")
        self.assertIn("- App facts: `bm_read` in `main`: `repos/github.com/o/app/facts.md`", seed)
        status = subprocess.run(["git", "-C", str(self.app), "status", "--porcelain"], capture_output=True, text=True)
        self.assertEqual(status.stdout, "")                                  # .git/info/exclude hides the file
        self.assertEqual(self.run_point()[0], "Notes pointer: 2 pointed, 0 to point, 1 not imported yet.")
        (self.target / "MEMORY.md").write_text("by Claude Code\n", encoding="utf-8")
        self.run_point(apply=True)                                           # a second run keeps MEMORY.md
        self.assertEqual((self.target / "MEMORY.md").read_text(encoding="utf-8"), "by Claude Code\n")

    def test_another_pointer_and_a_bad_file_stay(self):
        self.import_app()
        (self.app / ".claude").mkdir()
        (self.app / npt.SETTINGS).write_text(json.dumps({"autoMemoryDirectory": "~/elsewhere"}), encoding="utf-8")
        (self.tree / ".claude").mkdir()
        (self.tree / npt.SETTINGS).write_text("[1, 2]", encoding="utf-8")
        lines = self.run_point(apply=True)
        self.assertIn(f"- other pointer: {self.app}: its autoMemoryDirectory names another folder; it stays", lines)
        self.assertIn(f"- bad settings: {self.tree / npt.SETTINGS} is not a JSON object; fix it by hand", lines)
        self.assertEqual(json.loads((self.app / npt.SETTINGS).read_text())["autoMemoryDirectory"], "~/elsewhere")

    def test_new_files_after_the_round(self):
        self.import_app()
        self.run_point(apply=True)
        old = self.claude / "projects" / ns.folder_form(self.app) / "memory"
        (old / "later.md").write_text("A later fact from an older session.\n", encoding="utf-8")
        lines = self.run_point()
        self.assertIn("  the old folder has 1 new or changed files: import them with /scrat-build-notes app", lines)

    def test_the_daily_sync_applies_the_missing_ones(self):
        self.assertEqual(npt.apply_missing(self.home, self.cfg, self.claude), 0)
        self.import_app()
        self.assertEqual(npt.apply_missing(self.home, self.cfg, self.claude), 2)
        self.assertEqual(npt.apply_missing(self.home, self.cfg, self.claude), 0)
        self.assertTrue((self.target / "MEMORY.md").is_file())

    def test_memory_dirs(self):
        folder = ns.MemoryFolder("x", None, "org/test", "w (org folder)", "test")
        self.assertEqual(npt.memory_dir(self.home, folder), self.home / "knowledge" / "test" / "memory")
        folder = ns.MemoryFolder("x", None, "folder/w/site", "site (no git repo)", "test")
        self.assertEqual(npt.memory_dir(self.home, folder), self.home / "knowledge" / "test" / "memory")
        self.assertIsNone(npt.memory_dir(self.home, ns.MemoryFolder("x", None, None, "x", None)))


if __name__ == "__main__":
    unittest.main()
