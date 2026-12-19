"""Tests of the fix routine: the `scrat hook fix` command, its rows in the quality log through the PostToolUse hook,
and the Fix first list of the recall report. Temp folders only."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scrat import reads
from scrat import recall_report

PAGE = "repo1-docs:reference/page.md"


def git(path, *args):
    subprocess.run(["git", "-C", str(path), "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
                   check=True, capture_output=True)


class CommandTest(unittest.TestCase):
    def test_the_command_checks_its_items(self):
        def run(*args):
            out = subprocess.run([sys.executable, "-m", "scrat", "hook", "fix", *args],
                                 capture_output=True, text=True, timeout=30)
            return out.returncode, out.stdout
        code, out = run("a.md=fixed", "b.md=ACCEPTED")
        self.assertEqual(code, 0)
        self.assertIn("Recorded 2 fix steps (fixed, accepted)", out)
        for bad in (["a.md=ok"], ["a.md"], ["=fixed"], []):
            self.assertEqual(run(*bad)[0], 2, bad)
        self.assertEqual(reads.verdict_args('uv run --script hooks/agent_hook.py fix "a.md=fixed" && git diff',
                                            reads.FIX_CMD), ["a.md=fixed"])
        self.assertIsNone(reads.verdict_args('uv run --script hooks/agent_hook.py fix "a.md=fixed"'))
        self.assertEqual(reads.verdict_args('scrat --home "/a b" hook fix "a.md=fixed"', reads.FIX_CMD), ["a.md=fixed"])


class HookTest(unittest.TestCase):
    """End to end: a read, a fix and a decision through the PostToolUse hook of Bash."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(os.path.realpath(self.tmp.name))
        self.root, self.repo, self.docs = root, root / "work" / "w" / "repo1", root / "work" / "w" / "repo1" / "docs"
        (self.docs / "reference").mkdir(parents=True)
        (self.docs / "reference" / "page.md").write_text("# Page\n", encoding="utf-8")
        git(self.repo, "init", "-q")
        (self.repo / ".gitignore").write_text("docs/\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "start")
        (root / "map.toml").write_text('[orgs.test]\n', encoding="utf-8")
        (root / "local.toml").write_text(f'work_root = "{(root / "work").as_posix()}"\ndevice = "test"\n\n'
                                         '[groups]\nw = "test"\n\n[docs]\n"repo1-docs" = "w/repo1/docs"\n',
                                         encoding="utf-8")
        self.env = {**os.environ, "SCRAT_HOME": str(root / "home"), "SCRAT_MAP": str(root / "map.toml"),
                    "SCRAT_LOCAL_MAP": str(root / "local.toml"), "SCRAT_STATE_DIR": str(root / "state"),
                    "SCRAT_LOG_DIR": str(root / "logs"), "SCRAT_NO_PULL": "1", "SCRAT_NO_SYNC": "1",
                    "SCRAT_TODAY": "2026-12-18", "CLAUDE_CONFIG_DIR": str(root / "claude")}

    def tearDown(self):
        self.tmp.cleanup()

    def hook(self, data):
        out = subprocess.run([sys.executable, "-m", "scrat", "hook", "record"], input=json.dumps(data),
                             capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual((out.returncode, out.stderr), (0, ""))

    def tool(self, name, given):
        self.hook({"session_id": "f1", "cwd": str(self.repo), "tool_name": name, "tool_input": given,
                   "tool_response": {"stdout": ""}})

    def test_fix_rows_go_to_the_quality_log(self):
        self.tool("Read", {"file_path": str(self.docs / "reference" / "page.md")})
        before = reads.version(self.docs / "reference" / "page.md")
        (self.docs / "reference" / "page.md").write_text("# Page\n\nFixed.\n", encoding="utf-8")
        self.tool("Bash", {"command": f'scrat --home "{self.root.as_posix()}/home" hook fix "{PAGE}=fixed"'})
        self.tool("Bash", {"command": f'uv run --script /x/hooks/agent_hook.py fix "{PAGE}=accepted"'})
        files = list((self.root / "quality").rglob("*.jsonl"))
        self.assertEqual([f.name for f in files], [f"{date.today().year}.jsonl"])     # one file a year
        rows = [json.loads(line) for line in files[0].read_text(encoding="utf-8").splitlines()]
        after = reads.version(self.docs / "reference" / "page.md")
        self.assertEqual([(r["event"], r["repo"], r["path"], r["step"], r["by"]) for r in rows],
                         [("fix", "repo1-docs", "reference/page.md", "fixed", "agent"),
                          ("fix", "repo1-docs", "reference/page.md", "accepted", "owner")])
        self.assertEqual((rows[0]["before"], rows[0]["after"], rows[0]["way"]), (before, after, "a"))
        self.assertNotIn("Fixed.", files[0].read_text(encoding="utf-8"))      # versions only, no text
        recall = [json.loads(line) for f in (self.root / "logs").rglob("*.jsonl")
                  for line in f.read_text(encoding="utf-8").splitlines()]
        self.assertFalse([r for r in recall if r["event"] in ("fix", "verdict")])   # a fix gives no verdict


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.old = {k: os.environ.get(k) for k in ("SCRAT_LOG_DIR", "SCRAT_STATE_DIR")}
        os.environ.update({"SCRAT_LOG_DIR": str(self.base / "logs"), "SCRAT_STATE_DIR": str(self.base / "state")})

    def tearDown(self):
        for key, value in self.old.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)
        self.tmp.cleanup()

    def write(self, folder, name, rows):
        (self.base / folder / "dev1").mkdir(parents=True, exist_ok=True)
        with open(self.base / folder / "dev1" / name, "a", encoding="utf-8") as out:
            out.writelines(json.dumps(r) + "\n" for r in rows)

    def test_fix_states(self):
        steps = [("2026-12-17T10:00", "fixed"), ("2026-12-17T11:00", "accepted")]
        self.assertEqual(recall_report.fix_state(steps, "2026-12-16T09:00"), "done")
        self.assertIsNone(recall_report.fix_state(steps, "2026-12-17T12:00"))          # a new stale verdict after
        self.assertEqual(recall_report.fix_state(steps[:1], "2026-12-16T09:00"), "waiting")
        self.assertEqual(recall_report.fix_state([*steps[:1], ("2026-12-17T11:00", "rejected")], "2026-12-16"),
                         "rejected")
        self.assertEqual(recall_report.fix_state([("2026-12-17T10:00", "edited"), ("2026-12-17T12:00", "fixed")],
                                                 "2026-12-16"), "waiting")

    def test_fix_first_list(self):
        def verdict(path, time, verdict, reason=""):
            return {"time": time, "device": "dev1", "session": "s1", "project": "p", "event": "verdict",
                    "repo": "memory", "path": path, "version": "v1", "verdict": verdict, "by": "agent",
                    "reason": reason}

        def fix(path, time, step):
            return {"time": time, "device": "dev1", "session": "s2", "project": "p", "event": "fix",
                    "repo": "memory", "path": path, "step": step}
        self.write("logs", "2026-12.jsonl", [verdict("a.md", "2026-12-16T10:00:00+07:00", "stale", "old route"),
                                             verdict("b.md", "2026-12-16T10:00:00+07:00", "wrong", "never true"),
                                             verdict("c.md", "2026-12-16T10:00:00+07:00", "stale", "moved"),
                                             verdict("d.md", "2026-12-16T10:00:00+07:00", "stale", "moved")])
        self.write("quality", "2026.jsonl", [fix("a.md", "2026-12-17T10:00:00+07:00", "fixed"),
                                             fix("a.md", "2026-12-17T10:05:00+07:00", "accepted"),
                                             fix("b.md", "2026-12-17T10:00:00+07:00", "fixed"),
                                             fix("c.md", "2026-12-17T10:00:00+07:00", "fixed"),
                                             fix("c.md", "2026-12-17T10:05:00+07:00", "rejected")])
        text = recall_report.run({}, date(2026, 12, 10), date(2026, 12, 18))
        fix_first = text.split("## Fix first")[1].split("##")[0]
        self.assertNotIn("a.md", fix_first)                                     # fixed and accepted
        self.assertIn("- b.md (memory): 1 wrong (last: never true), fixed, waiting for the owner", fix_first)
        self.assertIn("- c.md (memory): 1 stale (last: moved), the owner rejected the fix", fix_first)
        self.assertIn("- d.md (memory): 1 stale (last: moved)\n", fix_first)


if __name__ == "__main__":
    unittest.main(verbosity=2)
