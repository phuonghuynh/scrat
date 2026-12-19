"""Tests of the hook command (scrat hook): start, precompact, postcompact and the read trace, end to end with a temp
notes repo, a temp source repo and temp logs. No network, no Docker."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TODAY = "2026-12-14"
NOTE = "acme/architecture.md"
INDEX = "repos/github.com/acme/app/index.md"
HUB = "# Acme architecture\n\n## Summary\n\nThe app talks to one API. The API owns the data.\n\nMore text.\n"


def git(path, *args):
    subprocess.run(["git", "-C", str(path), "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
                   check=True, capture_output=True)


def make_home(base):
    """A notes repo with an org hub note and a repo index note that links one note."""
    home = base / "home"
    for rel, text in ((NOTE, HUB), (INDEX, f"# app\n\n- Basic Memory: `bm_read` in `main`: `{NOTE}`\n"),
                      ("tasks/acme/2026-12.md", "# acme tasks, 2026-12\n\n## 2026-12-14 Mon\n\n- [ ] app: Ship it `t-aaaa`\n")):
        (home / "knowledge" / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / "knowledge" / rel).write_text(text, encoding="utf-8")
    (home / "scrat.toml").write_text('[orgs.acme]\ncalendar = "knowledge/tasks/acme"\nhub = "acme/architecture.md"\n\n'
                                     '[remotes]\n"github.com/acme" = "acme"\n', encoding="utf-8")
    return home


def env_for(base, home, **extra):
    return {**os.environ, "SCRAT_HOME": str(home), "SCRAT_TODAY": TODAY, "SCRAT_LOG_DIR": str(base / "logs"),
            "SCRAT_STATE_DIR": str(base / "state"), "SCRAT_NO_PULL": "1", "SCRAT_NO_SYNC": "1",
            "CLAUDE_CONFIG_DIR": str(base / "claude"), **extra}


def run_hook(env, command, data, raw=None):
    return subprocess.run([sys.executable, "-m", "scrat", "hook", command], capture_output=True, text=True, env=env,
                          input=raw if raw is not None else json.dumps(data), timeout=60)


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(os.path.realpath(self.tmp.name))
        self.home = make_home(self.base)
        (self.home / "scrat.local.toml").write_text(f'work_root = "{(self.base / "work").as_posix()}"\n'
                                                    'device = "test"\n', encoding="utf-8")
        self.repo = self.base / "work" / "acme" / "app"
        self.repo.mkdir(parents=True)
        git(self.repo, "init", "-q")
        git(self.repo, "remote", "add", "origin", "git@github.com:Acme/App.git")
        self.env = env_for(self.base, self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def hook(self, command, data):
        out = run_hook(self.env, command, data)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stderr, "")
        return out.stdout

    def rows(self):
        return [json.loads(line) for f in (self.base / "logs").rglob("*.jsonl")
                for line in f.read_text(encoding="utf-8").splitlines()]

    def test_not_a_repo_and_bad_input_never_fail(self):
        folder = self.base / "plain"
        folder.mkdir()
        self.assertIn("not in a git repo", self.hook("start", {"cwd": str(folder)}))
        out = run_hook(self.env, "start", None, raw="{not json")
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        self.assertIn("scrat hook start: JSONDecodeError", out.stderr)

    def test_start_precompact_postcompact(self):
        out = self.hook("start", {"cwd": str(self.repo), "source": "startup", "session_id": "s1"})
        self.assertIn("Project: github.com/acme/app (org: acme).", out)
        self.assertIn(f"Read first: bm_read in project main: {INDEX}", out)
        self.assertIn(f"- {NOTE}: The app talks to one API.", out)
        self.assertIn("- today app: Ship it `t-aaaa`", out)
        self.assertIn("Daily review of the org acme", out)
        self.assertIn(f'scrat --home "{self.home.as_posix()}" tasks log|add|done|move|list', out)
        self.assertIn("This device is not in step with the notes repo (hooks, SCRAT_HOME)", out)    # no hooks in a temp config
        self.assertLessEqual(len(out), 2000 + 1000 + 1500)
        pre = self.hook("precompact", {"cwd": str(self.repo), "trigger": "manual"})
        self.assertIn(f"{INDEX}, {NOTE}.", pre)
        self.assertIn("calendar folder knowledge/tasks/acme", pre)
        self.hook("postcompact", {"cwd": str(self.repo), "trigger": "auto", "session_id": "s1",
                                  "compact_summary": f"kept {INDEX}"})
        rows = self.rows()
        self.assertEqual([r["event"] for r in rows], ["start", "compact"])
        self.assertEqual((rows[0]["device"], rows[0]["notes"], rows[0]["open_tasks"]), ("test", [NOTE], 1))
        self.assertEqual(set(rows[0]["versions"]), {NOTE})
        self.assertEqual(rows[1]["kept"], [INDEX])
        self.assertNotIn("s1", json.dumps(rows))                       # the session ID is hashed

    def test_a_pinned_kit_version_that_differs_is_named(self):
        from scrat import __version__
        with open(self.home / "scrat.toml", "a", encoding="utf-8") as out:
            out.write('\n[kit]\nversion = "v9.9.9"\n')
        out = self.hook("start", {"cwd": str(self.repo), "source": "startup", "session_id": "s1"})
        if os.name == "nt":                                 # the sync cannot replace the running kit
            self.assertIn("not in step with the notes repo (hooks, SCRAT_HOME)", out)
            self.assertIn(f"This device runs kit {__version__}, pinned v9.9.9. On Windows", out)
            self.assertIn("run uv tool install --force git+https://github.com/phuonghuynh/scrat@v9.9.9.", out)
        else:
            self.assertIn(f"not in step with the notes repo (hooks, SCRAT_HOME, kit {__version__}, pinned v9.9.9)", out)
            self.assertNotIn("On Windows", out)

    def test_compact_start_gives_the_full_summary_and_a_reminder(self):
        out = self.hook("start", {"cwd": str(self.repo), "source": "compact", "session_id": "s1"})
        self.assertIn("The API owns the data.", out)
        self.assertIn("After this compaction", out)

    def test_text_and_input_are_utf8_on_each_os(self):
        (self.home / "knowledge" / NOTE).write_text(HUB.replace("one API", "one API → Đà Nẵng"), encoding="utf-8")
        env = {**self.env, "PYTHONIOENCODING": "cp1252"}       # the code page of a Windows pipe
        data = json.dumps({"cwd": str(self.repo), "source": "startup", "session_id": "ồ"}, ensure_ascii=False)
        out = subprocess.run([sys.executable, "-m", "scrat", "hook", "start"], input=data.encode("utf-8"),
                             capture_output=True, env=env, timeout=60)
        self.assertEqual((out.returncode, out.stderr), (0, b""))
        self.assertIn("one API → Đà Nẵng", out.stdout.decode("utf-8"))

    def test_a_skipped_remote_gets_memory_only(self):
        (self.home / "scrat.toml").write_text('[remotes]\n"github.com/acme" = "skip"\n', encoding="utf-8")
        out = self.hook("start", {"cwd": str(self.repo), "source": "startup", "session_id": "s1"})
        self.assertIn("(org: skip)", out)
        self.assertNotIn("Tasks of app", out)


class ReadTraceTest(unittest.TestCase):
    """The read and search events of the context trace (reads.py), with a temp docs checkout and temp logs."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(os.path.realpath(self.tmp.name))
        self.base, self.home = base, make_home(base)
        self.logs, self.docs = base / "logs", base / "work" / "demo" / "docs"
        (self.docs / "reference").mkdir(parents=True)
        (self.docs / "reference" / "page.md").write_text("# Page\n\nA docs page.\n", encoding="utf-8")
        (self.docs / "reference" / "data.json").write_text("{}\n", encoding="utf-8")
        (self.home / "scrat.local.toml").write_text(f'work_root = "{(base / "work").as_posix()}"\ndevice = "test"\n\n'
                                                    '[docs]\n"demo-docs" = "demo/docs"\n', encoding="utf-8")
        self.cwd = base / "work" / "acme" / "app"
        self.cwd.mkdir(parents=True)
        git(self.cwd, "init", "-q")
        git(self.cwd, "remote", "add", "origin", "https://github.com/acme/app.git")
        self.env = env_for(base, self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def hook(self, tool, given, response=None, session="r1"):
        data = {"session_id": session, "cwd": str(self.cwd), "tool_name": tool, "tool_input": given,
                "tool_response": response}
        out = run_hook(self.env, "record", data)
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))

    def rows(self):
        return [json.loads(line) for f in self.logs.rglob("*.jsonl") for line in f.read_text(encoding="utf-8").splitlines()]

    def test_reads_once_per_path_and_version(self):
        note = self.home / "knowledge" / NOTE
        self.hook("Read", {"file_path": str(note)})
        self.hook("Read", {"file_path": str(note), "offset": 20})                   # the same version: no new row
        self.hook("mcp__basic-memory__bm_read", {"identifier": "acme/architecture", "project": "main"})
        self.hook("Read", {"file_path": str(self.docs / "reference" / "page.md")})
        for skipped in (self.docs / "reference" / "data.json", self.home / "scrat.toml",
                        self.home / "knowledge" / "tasks" / "acme" / "2026-12.md"):
            self.hook("Read", {"file_path": str(skipped)})
        self.hook("Grep", {"pattern": "x"})
        rows = self.rows()
        self.assertEqual([(r["event"], r["repo"], r["path"], r["via"]) for r in rows],
                         [("read", "memory", NOTE, "file"), ("read", "demo-docs", "reference/page.md", "file")])
        want = subprocess.run(["git", "hash-object", "--no-filters", str(note)], capture_output=True,
                              text=True).stdout.strip()[:12]
        self.assertEqual(rows[0]["version"], want)
        self.assertEqual(rows[0]["project"], "github.com/acme/app")
        self.assertEqual(rows[0]["tool"], "Read")
        self.assertIn("ms", rows[0])
        self.assertNotIn("A docs page", json.dumps(rows))                           # no file content
        page = self.docs / "reference" / "page.md"
        page.write_text("# Page\n\nChanged.\n", encoding="utf-8")
        self.hook("Read", {"file_path": str(page)})                                 # a new version: a new row
        self.hook("mcp__basic-memory__bm_read", {"identifier": "acme/architecture"}, session="r2")
        rows = self.rows()
        self.assertEqual(len(rows), 4)
        self.assertNotEqual(rows[2]["version"], rows[1]["version"])
        self.assertEqual((rows[3]["path"], rows[3]["via"], rows[3]["tool"]), (NOTE, "bm", "bm_read"))

    def test_search_logs_paths_and_a_query_hash(self):
        text = (f"Results for 'api owner' in project 'main':\n\n- {NOTE} | Acme architecture\n"
                "    8: # Acme architecture\n- tasks/acme/2026-12.md | Tasks\n- gone/note.md | Gone\n")
        for response in (json.dumps({"result": text}), [{"type": "text", "text": json.dumps({"result": text})}]):
            self.hook("mcp__basic-memory__bm_search", {"query": "api owner", "project": "main"}, response)
        rows = self.rows()
        self.assertEqual([r["event"] for r in rows], ["search", "search"])      # each search is logged
        self.assertEqual(rows[0]["paths"], [NOTE, "gone/note.md"])               # no task copy
        self.assertEqual(rows[0]["versions"][1], None)
        self.assertEqual(rows[0]["query_chars"], 9)
        self.assertEqual(rows[0], {**rows[1], "time": rows[0]["time"], "ms": rows[0]["ms"]})
        self.assertNotIn("api owner", json.dumps(rows))                          # no query text
        self.assertNotIn("Acme architecture", json.dumps(rows))


if __name__ == "__main__":
    unittest.main(verbosity=2)
