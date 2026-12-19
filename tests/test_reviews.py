"""Tests of the board review sync (reviews.py and scrat tasks reviews, done and move): a temp map, a temp docs board
and a Markdown calendar; no GitHub. Run with `uv run --script hooks/test_reviews.py`."""
from datetime import date
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
from scrat import repo_map
from scrat import reviews

BOARD = """# Proposals board

## Live, with open checks

| Proposal | Live since | Review on | Open |
| --- | --- | --- | --- |
| [Back up `acme-portal`: S3 Replication](202612011200-backup/proposal.md) (P1) | 2026-12-11 | 2026-12-18 | x |
| [A very long title that goes on and on about one small thing, so the task title is cut short at the limit](202612021200-long/proposal.md) | 2026-12-12 | 2026-12-20 | x |
| [New and alone](202612031200-new/proposal.md) | 2026-12-13 | 2026-12-21 | x |

## Designs, not built

| Proposal | Status | Open |
| --- | --- | --- |
| [A design](202612041200-design/proposal.md) | Design | D1 |
"""


def git(path, *args):
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


class ReviewsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(os.path.realpath(self.tmp.name))
        self.app, self.cal = base / "work" / "w" / "app", base / "cal"
        (self.app / "docs" / "proposals").mkdir(parents=True)
        git(self.app, "init", "-q")
        git(self.app / "docs", "init", "-q")
        (self.app / "docs" / "proposals" / "index.md").write_text(BOARD, encoding="utf-8")
        self.cal.mkdir()
        (self.cal / "2026-12.md").write_text(
            "# test tasks, 2026-12\n\n## 2026-12-18 Fri\n\n- [ ] app: Board review: Back up acme-portal: S3 Replication "
            "`t-aaaa`\n\n## 2026-12-19 Sat\n\n- [ ] app: Board review: A very long title that goes on and on about one "
            "small thing, so the task title is cut… `t-bbbb`\n- [ ] app: Board review: An old one that left Live "
            "`t-cccc`\n- [ ] other: Board review: A repo with no board here `t-dddd`\n\n## 2026-12-21 Mon\n\n"
            "- [x] app: Board review: New and alone `t-eeee` done 2026-12-17\n", encoding="utf-8")
        (base / "map.toml").write_text(f'[orgs.test]\ncalendar = "{self.cal.as_posix()}"\n', encoding="utf-8")
        (base / "local.toml").write_text(f'work_root = "{(base / "work").as_posix()}"\ndevice = "test"\n\n[groups]\nw = "test"\n\n'
                                         '[docs]\n"app-docs" = "w/app/docs"\n', encoding="utf-8")
        self.env = {**os.environ, "SCRAT_MAP": str(base / "map.toml"),
                    "SCRAT_LOCAL_MAP": str(base / "local.toml"), "SCRAT_NO_PULL": "1"}
        self.old = {k: os.environ.get(k) for k in ("SCRAT_MAP", "SCRAT_LOCAL_MAP")}
        os.environ.update({k: self.env[k] for k in self.old})

    def tearDown(self):
        for key, value in self.old.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)
        self.tmp.cleanup()

    def cli(self, *args):
        out = subprocess.run([sys.executable, "-m", "scrat", "tasks", "--calendar", str(self.cal), "--org", "test",
                              "--today", "2026-12-17", *args], capture_output=True, text=True, env=self.env)
        return out.returncode, out.stdout + out.stderr

    def test_live_rows_and_the_fixes(self):
        rows = reviews.live_rows(BOARD)
        self.assertEqual([r[0][:24] for r in rows], ["Back up `acme-portal`: S", "A very long title that g",
                                                     "New and alone"])
        self.assertEqual(rows[0][1], date(2026, 12, 18))
        cfg = {"work_root": str(self.app.parents[1]), "groups": {"w": "test"}, "docs": {"app-docs": "w/app/docs"}}
        all_rows, read = reviews.all_rows(cfg)
        self.assertEqual(read, {"app"})
        tasks = reviews.review_tasks({"test": self.cal})
        fixes = {(f.kind, f.task_id or f.title) for f in reviews.compare(all_rows, tasks, read)}
        self.assertEqual(fixes, {("move", "t-bbbb"), ("add", "New and alone"), ("close", "t-cccc")})   # t-aaaa matches
        closed = reviews.review_tasks({"test": self.cal}, done=True)
        fixes = {(f.kind, f.task_id or f.title) for f in reviews.compare(all_rows, tasks, read, closed)}
        self.assertIn(("docs", "t-eeee"), fixes)                  # the owner closed it on its Review on date
        self.assertNotIn(("add", "New and alone"), fixes)         # no task comes back
        early = [(o, t) for o, t in closed]
        early[0][1].day = date(2026, 12, 14)                      # a close for an earlier review date
        kinds = {f.kind for f in reviews.compare(all_rows, tasks, read, early)}
        self.assertIn("add", kinds)
        self.assertNotIn("docs", kinds)
        self.assertNotIn("`", reviews.short("Back up `acme-portal`"))

    def test_done_and_move_follow_the_board(self):
        code, out = self.cli("done", "t-aaaa")
        self.assertNotEqual(code, 0)
        self.assertIn("still under \"Live, with open checks\"", out)
        code, out = self.cli("move", "t-aaaa", "--date", "2026-12-22")
        self.assertNotEqual(code, 0)
        self.assertIn("has Review on 2026-12-18", out)
        self.assertEqual(self.cli("move", "t-bbbb", "--date", "2026-12-20")[0], 0)       # the board's own date
        self.assertEqual(self.cli("done", "t-cccc")[0], 0)                                # no Live row: free
        self.assertEqual(self.cli("done", "t-aaaa", "--force")[0], 0)
        text = (self.cal / "2026-12.md").read_text()
        self.assertIn("- [x] app: Board review: An old one that left Live `t-cccc` done 2026-12-17", text)

    def test_start_line(self):
        project = repo_map.Project(top=self.app, key="local/w/app", name="app", org="test", calendar=self.cal)
        line = reviews.start_line(project, {}, [("app-docs", self.app / "docs")])
        self.assertIn("The owner closed 1 review tasks of app whose proposals are still Live (New and alone)", line)
        self.assertIn("Board reviews of app differ from the worklog (1 to move, 1 to close)", line)
        self.assertIn("run scrat tasks reviews to read", line)
        line = reviews.start_line(project, {}, [("app-docs", self.app / "docs")], 'scrat --home "/h" tasks')
        self.assertIn('then scrat --home "/h" tasks reviews --apply', line)
        (self.app / "docs" / "proposals" / "index.md").write_text("# Proposals board\n", encoding="utf-8")
        self.assertIn("(3 to close)", reviews.start_line(project, {}, [("app-docs", self.app / "docs")]))


    def test_other_repos_line(self):
        zed = self.app.parents[0] / "zed" / "docs" / "proposals"
        zed.mkdir(parents=True)
        (zed / "index.md").write_text("## Live, with open checks\n\n| Proposal | Live since | Review on | Open |\n"
                                      "| --- | --- | --- | --- |\n| [Z thing](202612051200-z/proposal.md) | 2026-12-14 | "
                                      "2026-12-21 | x |\n", encoding="utf-8")
        with open(self.cal / "2026-12.md", "a") as out:
            out.write("- [x] zed: Board review: Z thing `t-zzzz` done 2026-12-17\n")
        cfg = {"work_root": str(self.app.parents[1]), "orgs": {"test": {"calendar": str(self.cal)}},
               "docs": {"app-docs": "w/app/docs", "zed-docs": "w/zed/docs"}}
        project = repo_map.Project(top=self.app, key="local/w/app", name="app", org="test", calendar=self.cal)
        line = reviews.other_line(project, cfg, [("app-docs", (self.app / "docs").resolve())])
        self.assertIn("Docs reviews due in other repos", line)
        self.assertIn(": zed 1.", line)
        self.assertNotIn("app", line.split(":", 1)[1])                       # the own repo has its own line


    def test_docs_labels_follow_the_board(self):
        from scrat import worklog as wl
        add, remove = reviews.docs_plan({"t-aaaa": "fix", "t-bbbb": "fix"},
                                        {"t-bbbb": (7, "app"), "t-cccc": (8, "app"), "t-dddd": (9, "zed")}, {"app"})
        self.assertEqual((add, remove), (["t-aaaa"], ["t-cccc"]))          # zed's board was not read: kept
        calls = []

        def gh(args, stdin=None):
            calls.append(args)
            if args[:2] == ["issue", "list"]:
                return ('[{"number": 7, "body": "Task ID: `t-bbbb`\\nSource repo: `app`"}, '
                        '{"number": 9, "body": "no id"}]')
            if args[:2] == ["issue", "view"]:
                return ('{"comments": [{"author": {"login": "owner"}, "createdAt": "2026-12-17T10:00:00Z", '
                        '"body": "Postpone to 2027-01-10"}, {"author": {"login": "owner"}, "createdAt": "2026-12-17T'
                        '10:01:00Z", "body": "[agent-memory] Closed while its proposal is still Live"}]}')
            if args[:2] == ["label", "create"]:
                raise wl.GhError("label with name \"docs-review-due\" already exists")
            return ""
        worklog = wl.Worklog("o", 1, "o/worklog", gh)
        self.assertEqual(worklog.labeled(wl.DOCS_LABEL), {"t-bbbb": (7, "app")})
        self.assertEqual(worklog.comments(7), [("owner", "2026-12-17", "Postpone to 2027-01-10")])   # no marker
        worklog.ensure_label(wl.DOCS_LABEL, "FBCA04", "x")                      # already there: no error
        worklog.mark(7, wl.DOCS_LABEL, False, "[scrat] Done")
        self.assertIn(["issue", "edit", "7", "-R", "o/worklog", "--remove-label", wl.DOCS_LABEL], calls)
        self.assertEqual(calls[-1][:3], ["issue", "comment", "7"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
