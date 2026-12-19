"""Tests of the context trace (verdicts, freshness check, recall report) and of the decision records (start hook
line, record checks of check-links). Temp folders only."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scrat import check_links
from scrat import freshness
from scrat import reads
from scrat import recall_report
from scrat import records
from scrat import repo_map

NOTE = "acme/architecture.md"
TODAY = "2026-12-16"


def git(path, *args):
    subprocess.run(["git", "-C", str(path), "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
                   check=True, capture_output=True)


class VerdictTest(unittest.TestCase):
    """End to end: reads, the verdict command through the Bash hook, and the list in the finish block."""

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
        self.note = root / "home" / "knowledge" / NOTE
        self.note.parent.mkdir(parents=True)
        self.note.write_text("# Acme architecture\n", encoding="utf-8")
        (root / "home" / "scrat.toml").write_text('[orgs.test]\n', encoding="utf-8")
        (root / "home" / "scrat.local.toml").write_text(
            f'work_root = "{(root / "work").as_posix()}"\ndevice = "test"\n\n[groups]\nw = "test"\n\n'
            '[docs]\n"repo1-docs" = "w/repo1/docs"\n', encoding="utf-8")
        self.env = {**os.environ, "SCRAT_HOME": str(root / "home"), "SCRAT_STATE_DIR": str(root / "state"),
                    "SCRAT_LOG_DIR": str(root / "logs"), "SCRAT_NO_PULL": "1", "SCRAT_NO_SYNC": "1",
                    "SCRAT_TODAY": TODAY, "CLAUDE_CONFIG_DIR": str(root / "claude")}
        self.cli = f'scrat --home "{(root / "home").as_posix()}" hook'

    def tearDown(self):
        self.tmp.cleanup()

    def hook(self, command, data, code=0):
        out = subprocess.run([sys.executable, "-m", "scrat", "hook", command], input=json.dumps(data),
                             capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual((out.returncode, out.stderr), (code, ""))
        return out.stdout

    def tool(self, name, given, response=None):
        return self.hook("record", {"session_id": "v1", "cwd": str(self.repo), "tool_name": name,
                                    "tool_input": given, "tool_response": response or {"stdout": ""}})

    def stop(self, active=False):
        out = self.hook("finish", {"session_id": "v1", "cwd": str(self.repo), "stop_hook_active": active})
        return json.loads(out)["reason"] if out.strip() else None

    def rows(self, event):
        return [r for f in (self.root / "logs").rglob("*.jsonl") for line in f.read_text(encoding="utf-8").splitlines()
                for r in [json.loads(line)] if r["event"] == event]

    def test_the_command_checks_its_items(self):
        def run(*args):
            out = subprocess.run([sys.executable, "-m", "scrat", "hook", "verdict", *args],
                                 capture_output=True, text=True, timeout=30)
            return out.returncode, out.stdout
        code, out = run(f"{NOTE}=ok", "x.md=stale:the route moved", "missing:how to renew certs")
        self.assertEqual(code, 0)
        self.assertIn("Recorded 3 verdicts by agent (1 ok, 1 stale, 1 missing)", out)
        for bad in (["x.md=great"], ["x.md=wrong"], ["missing:"], ["plain"], [], ["--by", "boss", "x.md=ok"]):
            self.assertEqual(run(*bad)[0], 2, bad)
        by, items = reads.parse_verdicts(["--by", "owner", "a.md=WRONG: two\n lines " + "x" * 300])
        self.assertEqual(by, "owner")
        self.assertEqual(items[0][:2], ("a.md", "wrong"))
        self.assertEqual(len(items[0][2]), reads.REASON_MAX)
        self.assertNotIn("\n", items[0][2])
        self.assertEqual(reads.verdict_args('uv run --script "/a b/hooks/agent_hook.py" verdict "a.md=stale:x; y" '
                                            '&& echo done'), ["a.md=stale:x; y"])
        self.assertEqual(reads.verdict_args('scrat --home "/a b/home" hook verdict "a.md=ok" | cat'), ["a.md=ok"])
        self.assertEqual(reads.verdict_args("C:/bin/scrat.EXE hook verdict a.md=ok"), ["a.md=ok"])
        self.assertIsNone(reads.verdict_args("echo agent_hook.py"))
        self.assertIsNone(reads.verdict_args("scrat hook fix a.md=fixed"))

    def test_reads_join_the_block_and_verdicts_clear_them(self):
        self.hook("start", {"session_id": "v1", "cwd": str(self.repo), "source": "startup"})
        self.tool("Read", {"file_path": str(self.note)})
        self.tool("Read", {"file_path": str(self.docs / "reference" / "page.md")})
        self.assertIsNone(self.stop())                       # a session that only reads: no block (D3)
        (self.repo / "app.py").write_text("x\n", encoding="utf-8")
        self.tool("Edit", {"file_path": str(self.repo / "app.py")}, {"success": True})
        reason = self.stop()
        self.assertIn(f"no verdict: {NOTE}, repo1-docs:reference/page.md.", reason)
        self.assertIn(f"{self.cli} verdict", reason)
        self.assertIsNone(self.stop(active=True))            # still never twice in a row
        (self.docs / "reference" / "page.md").write_text("# Page\n\nChanged after the read.\n", encoding="utf-8")
        self.tool("Bash", {"command": f'{self.cli} verdict "{NOTE}=ok" '
                                      '"repo1-docs:reference/page.md=stale:the page moved" "missing:cert renewal"'})
        rows = self.rows("verdict")
        self.assertEqual([(r["repo"], r["path"], r["verdict"]) for r in rows],
                         [("memory", NOTE, "ok"), ("repo1-docs", "reference/page.md", "stale"), (None, None, "missing")])
        read_versions = {r["path"]: r["version"] for r in self.rows("read")}
        self.assertEqual(rows[1]["version"], read_versions["reference/page.md"])   # the version that was read
        self.assertEqual((rows[1]["by"], rows[1]["reason"], rows[2]["reason"]), ("agent", "the page moved",
                                                                                  "cert renewal"))
        self.assertEqual(rows[0]["project"], "local/w/repo1")
        self.tool("Edit", {"file_path": str(self.repo / "app.py")}, {"success": True})
        self.assertNotIn("no verdict", self.stop())          # all judged: the block lists no path
        self.tool("Read", {"file_path": str(self.docs / "reference" / "page.md")})    # a new version
        self.assertIn("no verdict: repo1-docs:reference/page.md.", self.stop(active=False))


class FreshnessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(os.path.realpath(self.tmp.name))
        self.work, self.repo = base / "work", base / "work" / "g" / "app"
        (self.repo / "apps" / "api" / "src").mkdir(parents=True)
        (self.repo / "apps" / "api" / "src" / "main.ts").write_text("x\n", encoding="utf-8")
        git(self.repo, "init", "-q")
        git(self.repo, "remote", "add", "origin", "https://github.com/Own/App.git")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "start")
        self.cfg = {"work_root": str(self.work), "groups": {"g": "test"}, "docs": {}}
        self.repos = freshness.Repos(self.cfg)
        home = base / "home"
        (home / "knowledge").mkdir(parents=True)
        (home / "tools" / "sync.py").parent.mkdir()
        (home / "tools" / "sync.py").write_text("x\n", encoding="utf-8")         # a file of the notes repo
        self.patches = [mock.patch.object(repo_map, "ROOT", home),
                        mock.patch.object(repo_map, "KNOWLEDGE", home / "knowledge"),
                        mock.patch.object(check_links, "_repos", {}),
                        mock.patch.dict(os.environ, {"SCRAT_STATE_DIR": str(base / "state")})]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        self.tmp.cleanup()

    def test_code_paths_skip_examples(self):
        text = ("`apps/api/src/main.ts` `tools/sync.py`, `apps/api/` `github.com/o/r` `logs/YYYY-MM.jsonl` "
                "`~/.claude/x.json` `/abs/path.md` `s3://b/k.txt` `bm_read` `a/b` `docs/*.md` `apps/api/src/main.ts`")
        self.assertEqual(freshness.code_paths(text), ["apps/api/src/main.ts", "tools/sync.py", "apps/api/"])

    def test_paths_of_a_repo_note(self):
        self.assertEqual(self.repos.source("github.com/own/app"), self.repo)
        roots = [self.repo]
        state = lambda p: freshness.path_state(p, roots, self.repos)            # noqa: E731
        self.assertEqual(state("apps/api/src/main.ts"), "found")
        self.assertEqual(state("src/main.ts"), "found")                        # a tracked file ends with it
        self.assertEqual(state("apps/web/src/main.ts"), "missing")
        self.assertEqual(state("apps/api/"), "found")
        self.assertEqual(state("apps/old/"), "missing")
        self.assertEqual(state("backup/my/results/"), "skip")                  # likely an S3 prefix
        self.assertEqual(state("tools/sync.py"), "found")                      # a file of the notes repo
        self.assertEqual(state("g/app/apps/api/src/main.ts"), "found")         # a path under work_root
        self.assertEqual(state("g/gone/x.py"), "skip")                         # no checkout here
        self.assertEqual(freshness.path_state("apps/x.ts", [], self.repos), "skip")

    def test_check_note_and_start_line(self):
        note = self.work / "note.md"
        note.write_text("# App\n\nState on 2026-12-01. See [gone](gone.md). Code: `apps/api/src/main.ts`, "
                        "`apps/api/src/old.ts`.\n", encoding="utf-8")
        links = freshness.link_check()
        findings, unchecked = freshness.check_note("repos/github.com/own/app/index.md", note, self.repos, links)
        self.assertEqual(findings, ["broken link, line 3: gone.md", "code path not found: `apps/api/src/old.ts`"])
        self.assertFalse(unchecked)
        findings, unchecked = freshness.check_note("repos/github.com/own/none/index.md", note, self.repos, links)
        self.assertTrue(unchecked)
        self.assertEqual(freshness.start_line("github.com/own/app", []), "")    # no check run yet
        freshness.state_file().parent.mkdir(parents=True)
        freshness.state_file().write_text(json.dumps({"time": "2026-12-16T09:00:00+07:00", "notes": {
            "repos/github.com/own/app/index.md": {"findings": ["x"]}, NOTE: {"findings": ["y"]},
            "other/note.md": {"findings": ["z"]}, "repos/github.com/own/app/ok.md": {"findings": []}}}),
            encoding="utf-8")
        line = freshness.start_line("github.com/own/app", [NOTE])
        self.assertTrue(line.startswith("2 notes of this repo may be stale (freshness check of 2026-12-16): "))
        self.assertIn(NOTE, line)
        self.assertNotIn("other/note.md", line)


class ReportTest(unittest.TestCase):
    def test_lists_and_counts(self):
        with tempfile.TemporaryDirectory() as folder:
            logs, state = Path(folder) / "logs", Path(folder) / "state"
            (logs / "dev1").mkdir(parents=True)
            row = lambda event, s="a", t="2026-12-15T10:00:00+07:00", **f: json.dumps(  # noqa: E731
                {"time": t, "device": "dev1", "session": s, "project": "p", "event": event, **f})
            lines = [row("start", s=f"s{i}", notes=["big.md", NOTE], versions={"big.md": "v1"}) for i in range(10)]
            lines += [row("read", s=f"s{i}", repo="memory", path="big.md", version="v1", via="bm") for i in range(4)]
            lines += [row("verdict", s=f"s{i}", repo="memory", path="big.md", version="v1", verdict="unused",
                          by="agent", reason="") for i in range(3)]
            lines += [row("read", repo="memory", path=NOTE, version="v2", via="file"),
                      row("verdict", repo="memory", path=NOTE, version="v2", verdict="stale", by="owner",
                          reason="the route moved"),
                      row("verdict", repo=None, path=None, version=None, verdict="missing", by="agent",
                          reason="Cert renewal"),
                      row("verdict", s="b", repo=None, path=None, version=None, verdict="missing", by="agent",
                          reason="cert  renewal"),
                      row("search", paths=["big.md"], versions=["v1"], query_hash="h", query_chars=3),
                      row("start", t="2026-11-01T10:00:00+07:00", notes=["old.md"]), "{not json"]
            (logs / "dev1" / "2026-12.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
            (logs / "dev1" / "2026-11.jsonl").write_text(row("start", t="2026-11-30T10:00:00+07:00", notes=["x.md"]),
                                                         encoding="utf-8")
            env = {"SCRAT_LOG_DIR": str(logs), "SCRAT_STATE_DIR": str(state)}
            old = {k: os.environ.get(k) for k in env}
            os.environ.update(env)
            try:
                text = recall_report.run({}, date(2026, 12, 1), date(2026, 12, 16))
            finally:
                for key, value in old.items():
                    os.environ.pop(key) if value is None else os.environ.__setitem__(key, value)
        self.assertIn("Devices: dev1 (", text)
        self.assertIn("Searches: 1. Reads: 5 (4 with bm_read, 1 as files)", text)
        fix = text.split("## Fix first")[1].split("##")[0]
        self.assertIn(f"- {NOTE} (memory): 1 stale", fix)
        remove = text.split("## Remove from the start context")[1].split("##")[0]
        self.assertIn("- big.md: given 10 times, unused in 3 of 3 verdicts", remove)
        self.assertNotIn(NOTE, remove)
        self.assertIn("- Cert renewal (2 mentions)", text)
        self.assertIn("| memory | big.md | 10 | 4 | 4/10 | 0 | 0 | 0 | 3 | 1 | v1 |", text)    # s3 read, no verdict
        review = text.split("## Review in the start context (low read-through)")[1].split("##")[0]
        self.assertIn(f"- {NOTE}: given in 10 sessions, read in 0 (0%)", review)     # read only where not given
        self.assertNotIn("big.md", review)                                             # 4 of 10 sessions
        self.assertIn("Search→read: 0 of 1 searches had a top hit read later (0%).", text)
        self.assertNotIn("old.md", text)
        self.assertNotIn("x.md", text)


class RecordsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(os.path.realpath(self.tmp.name))
        self.top, self.docs = self.base / "work" / "g" / "app", self.base / "work" / "g" / "app" / "docs"
        self.explanation = self.docs / "explanation"

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        path = self.docs / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_start_line_counts_records_of_the_project_docs(self):
        project = repo_map.Project(top=self.top, key="github.com/o/app", name="app", org="t", calendar=None)
        cfg = {"work_root": str(self.base / "work"), "docs": {"app-docs": "g/app/docs", "other": "g/other/docs"}}
        self.assertEqual(records.start_line(project, cfg), "")
        self.write("explanation/technical/0002-queue.md", "x")
        self.write("explanation/architecture/0001-shape.md", "x")
        self.write("explanation/architecture/index.md", "x")
        self.write("explanation/ui/notes.md", "x")
        self.write("reference/architecture/index.md", "x")
        self.assertEqual(records.start_line(project, cfg),
                         "Decision records (app-docs: architecture 1, technical 1). Before a design change, read "
                         "docs/reference/architecture/index.md, docs/explanation/architecture/index.md, "
                         "docs/explanation/technical/index.md, then the records that the change touches.")

    def test_check_links_finds_records_out_of_order(self):
        links = check_links
        good = "# 0001 Shape\n\nStatus: Accepted 2026-12-16. Area: architecture. Source: x.\n"
        self.write("explanation/architecture/0001-shape.md", good)
        self.write("explanation/architecture/0002-old.md", good.replace("Accepted 2026-12-16",
                                                                       "Superseded by 0003, 2026-12-16"))
        self.write("explanation/architecture/0003-new.md", "# 0003 New\n\nStatus: maybe\n")
        self.write("explanation/architecture/index.md", "| 0001 | [Shape](0001-shape.md) | Accepted |\n"
                                                         "| 0002 | [Old](./0002-old.md) | Superseded |\n")
        self.write("explanation/technical/0004-queue.md", good)
        bad = [b.replace("\\", "/") for b in links.check(str(self.docs))]
        self.assertEqual(len(bad), 3, bad)
        self.assertTrue(any("0003-new.md  (no Status line" in b for b in bad))
        self.assertTrue(any("does not list the record 0003-new.md" in b for b in bad))
        self.assertTrue(any("technical/index.md  (missing" in b for b in bad))


class CommandTest(unittest.TestCase):
    """scrat freshness, recall-report and check-links on a temp notes repo with one docs checkout."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(os.path.realpath(self.tmp.name))
        self.home, self.docs = base / "home", base / "work" / "g" / "app" / "docs"
        (self.docs / "reference").mkdir(parents=True)
        (self.docs / "reference" / "page.md").write_text("# Page\n", encoding="utf-8")
        (self.docs / "index.md").write_text(
            "# Docs\n\n[ok](reference/page.md), [gone](reference/gone.md), [root](/reference/page.md),\n"
            "[any owner ok](https://github.com/someone/app-docs/blob/main/reference/page.md),\n"
            "[any owner gone](https://github.com/acme/app-docs/tree/main/reference/old.md),\n"
            "[not a docs repo](https://github.com/acme/other/blob/main/x.md), `[code](gone.md)`\n", encoding="utf-8")
        note = self.home / "knowledge" / "repos" / "github.com" / "acme" / "app" / "index.md"
        note.parent.mkdir(parents=True)
        note.write_text("# app\n\nSee [the page](https://github.com/acme/app-docs/blob/main/reference/old.md).\n",
                        encoding="utf-8")
        (self.home / "scrat.toml").write_text('[docs]\n"app-docs" = "g/app/docs"\n', encoding="utf-8")
        (self.home / "scrat.local.toml").write_text(f'work_root = "{(base / "work").as_posix()}"\n', encoding="utf-8")
        self.env = {**os.environ, "SCRAT_HOME": str(self.home), "SCRAT_STATE_DIR": str(base / "state"),
                    "SCRAT_LOG_DIR": str(self.home / "logs" / "recall")}

    def tearDown(self):
        self.tmp.cleanup()

    def scrat(self, *args):
        return subprocess.run([sys.executable, "-m", "scrat", *args], capture_output=True, text=True, env=self.env,
                              timeout=60)

    def test_check_links_of_the_docs_table_and_of_a_folder(self):
        out = self.scrat("check-links")
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn(f"{self.docs}: 3 broken", out.stdout)
        self.assertIn("-> reference/gone.md", out.stdout)
        self.assertIn("-> /reference/page.md  (site-root link", out.stdout)
        self.assertIn("-> GitHub app-docs/reference/old.md", out.stdout)
        out = self.scrat("check-links", str(self.docs / "reference"))
        self.assertEqual((out.returncode, out.stdout.strip()), (0, f"{self.docs / 'reference'}: 0 broken"))

    def test_freshness_and_recall_report(self):
        out = self.scrat("freshness")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("Checked 1 notes: 1 with findings.", out.stdout)
        self.assertIn("broken link, line 3: app-docs/reference/old.md", out.stdout)
        out = self.scrat("recall-report", "--since", "2026-12-01")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("# Recall report, 2026-12-01 to", out.stdout)
        self.assertIn("- repos/github.com/acme/app/index.md (memory): freshness: broken link", out.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
