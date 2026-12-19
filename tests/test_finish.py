"""Tests of the finish check: the record and finish hooks, ack and clean, end to end with a temp map, a temp git repo
and a temp state folder. Both command forms count: `scrat [--home H] tasks|hook` and the older script names."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

TODAY = "2026-12-14"
DONE_OUTPUT = "knowledge/tasks/test/2026-12.md: - [x] repo1: Ship the fix `t-aaaa` done 2026-12-14"


def git(path, *args):
    subprocess.run(["git", "-C", str(path), "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
                   check=True, capture_output=True)


class FinishTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(os.path.realpath(self.tmp.name))
        self.root, self.repo, self.cal, self.copy = root, root / "work" / "w" / "repo1", root / "cal", root / "copy"
        self.repo.mkdir(parents=True)
        git(self.repo, "init", "-q")
        (self.repo / ".gitignore").write_text("scratch/\n", encoding="utf-8")
        (self.repo / "README.md").write_text("repo1\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "start")
        self.cal.mkdir()
        (self.cal / "2026-12.md").write_text("# test tasks, 2026-12\n\n## 2026-12-14 Mon\n\n"
                                             "- [ ] repo1: Ship the fix `t-aaaa`\n", encoding="utf-8")
        (root / "map.toml").write_text(
            f'[orgs.test]\ncalendar = "{self.cal.as_posix()}"\n\n[orgs.wl]\ncalendar = "{self.copy.as_posix()}"\n'
            'worklog = true\n\n[worklog]\nrepo = "o/worklog"\nproject = 1\n', encoding="utf-8")
        (root / "local.toml").write_text(f'work_root = "{(root / "work").as_posix()}"\ndevice = "test"\n'
                                         'unmatched = "skip"\n\n[groups]\nw = "test"\nskipped = "skip"\n',
                                         encoding="utf-8")
        self.env = {**os.environ, "SCRAT_HOME": str(root / "home"), "SCRAT_MAP": str(root / "map.toml"),
                    "SCRAT_LOCAL_MAP": str(root / "local.toml"), "SCRAT_STATE_DIR": str(root / "state"),
                    "SCRAT_LOG_DIR": str(root / "logs"), "SCRAT_NO_PULL": "1", "SCRAT_NO_SYNC": "1",
                    "SCRAT_TODAY": TODAY, "CLAUDE_CONFIG_DIR": str(root / "claude")}

    def tearDown(self):
        self.tmp.cleanup()

    def hook(self, command, data):
        out = subprocess.run([sys.executable, "-m", "scrat", "hook", command], input=json.dumps(data),
                             capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stderr, "")
        return out.stdout

    def start(self, session="s1"):
        self.hook("start", {"session_id": session, "cwd": str(self.repo), "source": "startup"})

    def edit(self, path, session="s1"):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text("changed\n", encoding="utf-8")
        return self.hook("record", {"session_id": session, "cwd": str(self.repo), "tool_name": "Edit",
                                    "tool_input": {"file_path": str(path)}, "tool_response": {"success": True}})

    def bash(self, command, stdout="", session="s1"):
        return self.hook("record", {"session_id": session, "cwd": str(self.repo), "tool_name": "Bash",
                                    "tool_input": {"command": command},
                                    "tool_response": {"stdout": stdout, "stderr": "", "interrupted": False}})

    def stop(self, active=False, session="s1"):
        out = self.hook("finish", {"session_id": session, "cwd": str(self.repo), "stop_hook_active": active})
        return json.loads(out) if out.strip() else None

    def test_an_edit_blocks_once_and_a_task_update_clears_it(self):
        self.start()
        self.assertIsNone(self.stop())
        self.edit(self.repo / "app.py")
        block = self.stop()
        self.assertEqual(block["decision"], "block")
        self.assertIn("repo1 (org test): 1 edits after the last task update (app.py)", block["reason"])
        self.assertIn("open: t-aaaa 2026-12-14 Ship the fix", block["reason"])
        self.assertIn(f'scrat --home "{(self.root / "home").as_posix()}" hook ack --reason', block["reason"])
        self.assertIsNone(self.stop(active=True))                                 # never twice in a row
        self.bash("uv run --script /x/tasks.py list --all", DONE_OUTPUT)          # a read is no update
        self.assertIsNotNone(self.stop())
        self.bash("cd /x && uv run --script /x/tasks.py done t-aaaa", DONE_OUTPUT)
        self.assertIsNone(self.stop())
        self.edit(self.repo / "app.py")
        self.bash('scrat --home "/a b/home" tasks list', DONE_OUTPUT)
        self.assertIsNotNone(self.stop())
        self.bash('"C:/tools/scrat.EXE" --home "/a b/home" tasks done t-aaaa', DONE_OUTPUT)    # the kit form
        self.assertIsNone(self.stop())

    def test_log_clears_the_mark_and_the_block_offers_it_first(self):
        self.start()
        self.edit(self.repo / "app.py")
        reason = self.stop()["reason"]
        self.assertLess(reason.index(" log \"what was done\""), reason.index("ack --reason"))
        self.assertIn("An ack never reaches the worklog", reason)
        self.bash("scrat tasks log \"Shipped the fix\"",
                  "knowledge/tasks/test/2026-12.md: - [x] repo1: Shipped the fix `t-cccc` done 2026-12-14")
        self.assertIsNone(self.stop())

    def test_a_shell_edit_blocks_and_ack_needs_a_reason(self):
        self.start()
        (self.repo / "made_by_shell.txt").write_text("x\n", encoding="utf-8")
        block = self.stop()
        self.assertIn("its git status changed", block["reason"])
        self.bash("uv run --script /x/hooks/agent_hook.py ack")
        self.assertIsNotNone(self.stop())
        self.bash('uv run --script /x/hooks/agent_hook.py ack --reason "a test file only, no task"')
        self.assertIsNone(self.stop())
        (self.repo / "other.txt").write_text("x\n", encoding="utf-8")
        self.assertIsNotNone(self.stop())
        self.bash('scrat --home /x hook ack --reason "a test file only"')                  # the kit form
        self.assertIsNone(self.stop())
        (self.repo / "made_by_shell.txt").write_text("more text, same file\n", encoding="utf-8")
        self.assertIsNone(self.stop())                                          # git status lines are the same

    def test_ignored_outside_and_skipped_files_set_no_mark(self):
        self.start()
        self.edit(self.repo / "scratch" / "notes.txt")
        self.edit(self.root / "elsewhere" / "file.txt")
        other = self.root / "work" / "skipped" / "repo2"
        other.mkdir(parents=True)
        git(other, "init", "-q")
        self.edit(other / "x.py")
        self.assertIsNone(self.stop())

    def test_the_first_edit_names_the_project(self):
        self.edit(self.repo / "app.py", session="s2")                           # no start hook in the repo
        self.assertIn("repo1", self.stop(session="s2")["reason"])

    def test_a_read_copy_edit_gets_a_warning_and_clears_nothing(self):
        self.start()
        self.edit(self.repo / "app.py")
        out = json.loads(self.edit(self.copy / "2026-12.md"))
        self.assertIn("read copy of the GitHub worklog", out["hookSpecificOutput"]["additionalContext"])
        self.assertIsNotNone(self.stop())

    def test_a_markdown_calendar_edit_clears_and_check_blocks_on_a_bad_line(self):
        self.start()
        self.edit(self.repo / "app.py")
        calendar = self.cal / "2026-12.md"
        self.hook("record", {"session_id": "s1", "tool_name": "Edit", "tool_input": {"file_path": str(calendar)}})
        self.assertIsNone(self.stop())
        calendar.write_text(calendar.read_text(encoding="utf-8") + "- [ ] repo1: a line with no ID\n", encoding="utf-8")
        block = self.stop()
        self.assertIn("Fix these calendar problems", block["reason"])

    def test_bad_input_never_fails(self):
        self.assertEqual(self.hook("finish", {}), "")
        self.assertEqual(self.hook("record", {"session_id": "s1", "tool_name": "Read"}), "")
        out = subprocess.run([sys.executable, "-m", "scrat", "hook", "finish"], input="{not json",
                             capture_output=True, text=True, env=self.env)
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_ack_and_clean_commands(self):
        run = lambda *args: subprocess.run([sys.executable, "-m", "scrat", "hook", *args],  # noqa: E731
                                           capture_output=True, text=True, env=self.env, stdin=subprocess.DEVNULL)
        self.assertEqual(run("ack").returncode, 2)
        self.assertEqual(run("ack", "--reason", " ").returncode, 2)
        self.assertEqual(run("ack", "--reason", "docs only").returncode, 0)
        self.start("old")
        self.start("new")
        sessions = self.root / "state" / "sessions"
        old = [p for p in sessions.glob("*.json")][0]
        week_ago = time.time() - 8 * 86400
        os.utime(old, (week_ago, week_ago))
        self.assertIn("Deleted 1 session state", run("clean").stdout)
        self.assertEqual(len(list(sessions.glob("*.json"))), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
