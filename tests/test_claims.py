"""Tests of the claims of a checkout (claims.py) and the private rules of a repo. Temp folders only."""
from contextlib import redirect_stdout
from datetime import date
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from scrat import agent_hook, claims, repo_map

HOUR = 3600


def git(path, *args):
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.com", *args], check=True,
                   capture_output=True)


class ClaimTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.home, self.app = base / "home", base / "work" / "acme" / "app"
        (self.home / "knowledge").mkdir(parents=True)
        self.app.mkdir(parents=True)
        git(self.app, "init", "-q", "-b", "main")
        git(self.app, "remote", "add", "origin", "https://github.com/acme-inc/app.git")
        git(self.app, "commit", "-q", "--allow-empty", "-m", "x")
        git(self.app, "worktree", "add", "-q", "-b", "fix", str(self.app.parent / "app-fix"))
        (self.home / "scrat.toml").write_text('[orgs.acme]\n[groups]\nacme = "acme"\n', encoding="utf-8")
        (self.home / "scrat.local.toml").write_text(f'work_root = "{(base / "work").as_posix()}"\n', encoding="utf-8")
        for patch in (mock.patch.object(repo_map, "ROOT", self.home), mock.patch.object(repo_map, "KNOWLEDGE", self.home / "knowledge"),
                      mock.patch.object(repo_map, "MAP", self.home / "scrat.toml"),
                      mock.patch.object(repo_map, "LOCAL_MAP", self.home / "scrat.local.toml"),
                      mock.patch.dict(os.environ, {"SCRAT_STATE_DIR": str(base / "state"), "SCRAT_LOG_DIR": str(base / "logs" / "recall"),
                                                   "SCRAT_NO_PULL": "1", "SCRAT_NO_SYNC": "1"})):
            patch.start()
            self.addCleanup(patch.stop)
        self.cfg = repo_map.load_maps()[0]

    def edit(self, session, top, now):
        return claims.edit(session, top / "src" / "a.py", self.cfg, now)

    def test_the_second_session_gets_one_warning(self):
        self.assertIsNone(self.edit("one", self.app, 1000))
        warning = self.edit("two", self.app, 1000 + 600)
        self.assertIn("on the branch main (last edit 10 min ago)", warning)
        self.assertIsNone(self.edit("two", self.app, 1000 + 700))           # once
        self.assertIsNone(self.edit("one", self.app, 1000 + 800))           # the first session is not warned
        self.assertIn("two sessions or more", claims.report(self.cfg, 1000 + 900))

    def test_a_worktree_is_no_conflict(self):
        self.edit("one", self.app, 1000)
        self.assertIsNone(self.edit("two", self.app.parent / "app-fix", 1001))
        report = claims.report(self.cfg, 1002)
        self.assertIn("| fix |", report)
        self.assertNotIn("two sessions", report)

    def test_a_claim_ends(self):
        self.edit("one", self.app, 1000)
        self.assertIsNone(self.edit("two", self.app, 1000 + 5 * HOUR))      # 4 hours by default
        claims.end("two")
        self.assertIsNone(self.edit("three", self.app, 1000 + 5 * HOUR + 1))
        self.assertEqual(claims.clean(self.cfg, 1000 + 5 * HOUR + 2), 1)
        short = {**self.cfg, "claims": {"hours": 0.5}}
        self.assertEqual(claims.live(short, 1000 + 6 * HOUR), [])

    def test_do_not_care_and_no_checkout(self):
        cfg = {**self.cfg, "groups": {"acme": "skip"}}
        claims.edit("one", self.app / "a", cfg, 1000)
        self.assertIsNone(claims.edit("two", self.app / "a", cfg, 1001))
        self.assertIsNone(claims.edit("two", self.home / "a", cfg, 1001))

    def test_a_bad_state_file_is_no_claim(self):
        claims.folder().mkdir(parents=True)
        for name, text in (("a", "["), ("b", "[]"), ("c", '{"tops": 1}')):
            (claims.folder() / f"{name}.json").write_text(text, encoding="utf-8")
        self.assertEqual(claims.live(self.cfg), [])
        self.assertIsNone(self.edit("one", self.app, 1000))

    def hook(self, function, **data):
        with redirect_stdout(io.StringIO()) as out:
            function(data, date(2026, 12, 25))
        return out.getvalue()

    def test_the_hooks(self):
        edit = {"tool_name": "Edit", "tool_input": {"file_path": str(self.app / "a.py")}, "cwd": str(self.app)}
        self.assertEqual(self.hook(agent_hook.record, session_id="one", **edit), "")
        self.assertIn("Another session edits this checkout",
                      self.hook(agent_hook.start, session_id="two", cwd=str(self.app)))
        out = json.loads(self.hook(agent_hook.record, session_id="two", **edit))
        self.assertIn("Another session", out["hookSpecificOutput"]["additionalContext"])
        self.hook(agent_hook.end, session_id="one")
        self.hook(agent_hook.end, session_id="two")
        self.assertNotIn("Another session", self.hook(agent_hook.start, session_id="three", cwd=str(self.app)))

    def test_the_private_rules_of_a_repo(self):
        file = self.home / "agents" / "repos" / "github.com" / "acme-inc" / "app.md"
        file.parent.mkdir(parents=True)
        file.write_text("Run make test.\n", encoding="utf-8")
        for folder in (self.app, self.app.parent / "app-fix"):
            out = self.hook(agent_hook.start, session_id="s", cwd=str(folder))
            self.assertIn("The owner's rules for this repo (private: do not copy them into the repo):\nRun make test.", out)
        file.write_text("x" * 5000, encoding="utf-8")
        out = self.hook(agent_hook.start, session_id="s", cwd=str(self.app))
        self.assertIn(f"Read all of it: {file}", out)
        self.assertNotIn("x" * 4001, out)
        self.assertIsNone(repo_map.private_rules("../../../etc/x"))


if __name__ == "__main__":
    unittest.main()
