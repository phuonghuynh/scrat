"""Tests of the memory import (notes_import.py): `scrat notes files`, `scrat notes log`, and the pre-commit check of
the notes repo with its hook. A temp work root, a temp Claude Code memory folder, a temp notes repo; no network."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scrat import notes_import as ni
from scrat import notes_scan as ns

FAKE_KEY = "AKIA" + "Q" * 16                    # made at run time: no key-like literal in the source
NOW = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)


def git(path, *args, check=True):
    return subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          check=check, capture_output=True, text=True)


class NotesImportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(os.path.realpath(self.tmp.name))
        self.home, self.claude, self.work = base / "home", base / "claude", base / "work"
        self.app = self.work / "w" / "app"
        self.app.mkdir(parents=True)
        git(self.app, "init", "-q")
        git(self.app, "remote", "add", "origin", "https://github.com/o/app.git")
        (self.work / "x" / "job").mkdir(parents=True)
        self.cfg = {"work_root": str(self.work), "groups": {"w": "test", "x": "other"},
                    "orgs": {"test": {}, "other": {"notes": False}}}
        self.memory = self.claude / "projects" / ns.folder_form(self.app) / "memory"
        self.memory.mkdir(parents=True)
        (self.memory / "MEMORY.md").write_text("- index\n", encoding="utf-8")
        (self.memory / "fact.md").write_text("---\nname: fact\nmetadata:\n  type: project\n---\nA fact.\n",
                                             encoding="utf-8")
        (self.memory / "key.md").write_text(f"---\ntype: reference\n---\nThe key {FAKE_KEY}.\n", encoding="utf-8")
        job = self.claude / "projects" / ns.folder_form(self.work / "x" / "job") / "memory"
        job.mkdir(parents=True)
        (job / "job.md").write_text("never read", encoding="utf-8")
        self.note = self.home / "knowledge" / "repos" / "github.com" / "o" / "app" / "facts.md"
        self.note.parent.mkdir(parents=True)
        self.note.write_text("# App facts\n\n- A fact.\n", encoding="utf-8")
        self.local = {"device": "dev"}

    def tearDown(self):
        self.tmp.cleanup()

    def files(self, repo="app", everything=False):
        return ni.files_report(self.cfg, self.home, self.claude, repo, everything)

    def log(self, ids, action, target=None):
        return ni.log(self.cfg, self.local, self.home, self.claude, ids, action, target, NOW)

    def test_files(self):
        text = self.files()
        self.assertIn("# Memory files: app, 2 new or changed", text)
        self.assertIn(f"| 1 | new | project | github.com/o/app:fact.md | – | {self.memory / 'fact.md'} |", text)
        self.assertIn("| 2 | new | reference | github.com/o/app:key.md | AWS key ID |", text)
        self.assertNotIn(FAKE_KEY, text)
        self.assertNotIn("MEMORY.md", text)
        self.assertIn("stays on this device (org other, D7)", self.files("job"))
        self.assertIn("No built-in memory folder matches nothing", self.files("nothing"))

    def test_log_rows_and_states(self):
        self.assertEqual(self.log(["github.com/o/app:fact.md"], "write", "repos/github.com/o/app/facts.md"),
                         ["Logged: github.com/o/app:fact.md write -> repos/github.com/o/app/facts.md"])
        lines = self.log(["github.com/o/app:key.md"], "write", "repos/github.com/o/app/facts.md")
        self.assertIn("the source has a AWS key ID: it stays out of the note", lines[0])
        rows = [json.loads(l) for l in (self.home / "logs" / "notes" / "dev" / "2026-12.jsonl").read_text().splitlines()]
        self.assertEqual(sorted(rows[0]), ["action", "device", "source", "target", "time", "version"])
        self.assertEqual(rows[0]["version"], ns.import_log(self.home)["github.com/o/app:fact.md"])
        self.assertNotIn(FAKE_KEY, json.dumps(rows))
        self.assertIn("Nothing new", self.files())
        self.assertIn("| 1 | imported |", self.files(everything=True))
        (self.memory / "fact.md").write_text("A changed fact.\n", encoding="utf-8")
        self.assertIn("| 1 | changed |", self.files())

    def test_log_refuses(self):
        cases = [(["github.com/o/app:none.md"], "write", "repos/github.com/o/app/facts.md", "Unknown source IDs"),
                 (["github.com/o/app:fact.md"], "write", None, "--target is needed"),
                 (["github.com/o/app:fact.md"], "write", "repos/github.com/o/app/missing.md", "write the note first"),
                 (["github.com/o/app:fact.md"], "write", "../outside.md", "write the note first"),
                 (["github.com/o/app:fact.md"], "copy", "x", "--action is one of"),
                 (["github.com/o/app:fact.md"], "move", None, "--target is needed"),
                 ([], "drop", None, "Give the source IDs")]
        for ids, action, target, reason in cases:
            with self.assertRaises(SystemExit) as caught:
                self.log(ids, action, target)
            self.assertIn(reason, str(caught.exception))
        self.note.write_text(f"# App facts\n\n- The key {FAKE_KEY}.\n", encoding="utf-8")
        with self.assertRaises(SystemExit) as caught:                        # a value never enters a note
            self.log(["github.com/o/app:key.md"], "write", "repos/github.com/o/app/facts.md")
        self.assertIn("has a pattern hit (AWS key ID)", str(caught.exception))
        self.assertNotIn(FAKE_KEY, str(caught.exception))
        self.assertIn("drop", self.log(["github.com/o/app:key.md"], "drop")[0])
        self.assertIn("rule -> app/CLAUDE.md", self.log(["github.com/o/app:fact.md"], "rule", "app/CLAUDE.md")[0])
        self.assertIn("move -> o/private:profile.md", self.log(["github.com/o/app:fact.md"], "move",
                                                               "o/private:profile.md")[0])

    def test_the_check_of_staged_files(self):
        git(self.home, "init", "-q")
        (self.home / "clean.md").write_text("# Clean\n", encoding="utf-8")
        git(self.home, "add", "clean.md")
        self.assertEqual(ni.check(self.home), ([], 0))
        (self.home / "bad.md").write_text(f"key {FAKE_KEY}\n", encoding="utf-8")
        git(self.home, "add", "bad.md")
        lines, code = ni.check(self.home)
        self.assertEqual((code, lines[0]), (1, "pre-commit: bad.md (AWS key ID)"))
        self.assertNotIn(FAKE_KEY, "\n".join(lines))

    def test_the_hook_stops_a_commit_with_a_key(self):
        git(self.home, "init", "-q")
        command = f'"{Path(sys.executable).as_posix()}" -m scrat'
        self.assertIn("check add:", ni.install_hook(self.home, apply=True, command=command))
        self.assertIn("check keep:", ni.install_hook(self.home, command=command))
        (self.home / "note.md").write_text("# A note\n", encoding="utf-8")
        git(self.home, "add", "note.md")
        self.assertEqual(git(self.home, "commit", "-q", "-m", "clean", check=False).returncode, 0)
        (self.home / "note.md").write_text(f"# A note\n\nkey {FAKE_KEY}\n", encoding="utf-8")
        git(self.home, "add", "note.md")
        blocked = git(self.home, "commit", "-q", "-m", "with a key", check=False)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("pre-commit: note.md (AWS key ID)", blocked.stdout + blocked.stderr)
        self.assertNotIn(FAKE_KEY, blocked.stdout + blocked.stderr)

    def test_a_hook_that_is_not_ours_stays(self):
        git(self.home, "init", "-q")
        hook = ni.hook_file(self.home)
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
        self.assertIn("is not ours", ni.install_hook(self.home, apply=True))
        self.assertEqual(hook.read_text(encoding="utf-8"), "#!/bin/sh\necho mine\n")
        self.assertIn("not a git repo", ni.install_hook(self.work))


if __name__ == "__main__":
    unittest.main()
