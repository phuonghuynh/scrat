"""Tests of the daily review (daily.py, scrat tasks daily and the start hook ask): a temp map, a temp docs board, a
Markdown calendar and a temp state folder; no GitHub. Run with `uv run --script hooks/test_daily.py`."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
from scrat import calendar_md as cal
from scrat import daily
from scrat import repo_map

TODAY = date(2026, 12, 19)
BOARD = ("# Proposals board\n\n## Live, with open checks\n\n| Proposal | Live since | Review on | Open |\n"
         "| --- | --- | --- | --- |\n| [Closed but Live](202612011200-x/proposal.md) | 2026-12-11 | 2026-12-18 | x |\n")
CALENDAR = ("# test tasks, 2026-12\n\n## 2026-12-17 Thu\n\n- [ ] app: Old work `t-aaaa`\n\n"
            "## 2026-12-18 Fri\n\n- [ ] zed: Board review: A Live one `t-bbbb`\n"
            "- [x] app: Board review: Closed but Live `t-cccc` done 2026-12-18\n\n"
            "## 2026-12-19 Sat\n\n- [ ] 09:30 zed: Work of today `t-dddd`\n- [x] app: Done today `t-eeee` done 2026-12-19\n\n"
            "## 2026-12-24 Thu\n\n- [ ] app: Later work `t-ffff`\n\n## No date\n\n- [ ] app: Some day `t-gggg`\n")
TODOS = [{"number": 7, "title": "Board review: A Live one", "repo": "zed", "task": "t-bbbb", "state": "OPEN"},
         {"number": 8, "title": "An idea", "repo": "app", "task": "t-zzzz", "state": "OPEN"},
         {"number": 9, "title": "No repo", "repo": None, "task": None, "state": "OPEN"},
         {"number": 10, "title": "Other org", "repo": "elsewhere", "task": "t-yyyy", "state": "OPEN"}]
CLOSED = [{"number": 11, "title": "Board review: Closed but Live", "repo": "app", "task": "t-cccc", "closed": "2026-12-18",
           "comments": [["example-owner", "2026-12-18", "It works now"]]},
          {"number": 12, "title": "Done today", "repo": "app", "task": "t-eeee", "closed": "2026-12-19",
           "comments": [["example-owner", "2026-12-19", "Old"], ["example-owner", "2026-12-19", "Trim the proposal"]]},
          {"number": 8, "title": "An idea", "repo": "app", "task": "t-zzzz", "closed": "2026-12-19",
           "comments": [["example-owner", "2026-12-19", "Also an agent to-do"]]},
          {"number": 13, "title": "Other org", "repo": "elsewhere", "task": "t-yyyy", "closed": "2026-12-19",
           "comments": [["example-owner", "2026-12-19", "Not this org"]]}]


class DailyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(os.path.realpath(self.tmp.name))
        self.cal, self.state = self.base / "cal", self.base / "state"
        self.app = self.base / "work" / "w" / "app"
        (self.app / "docs" / "proposals").mkdir(parents=True)
        subprocess.run(["git", "-C", str(self.app), "init", "-q"], check=True)
        (self.app / "docs" / "proposals" / "index.md").write_text(BOARD, encoding="utf-8")
        self.cal.mkdir()
        (self.cal / "2026-12.md").write_text(CALENDAR, encoding="utf-8")
        self.cfg = {"work_root": str(self.base / "work"), "orgs": {"test": {"calendar": str(self.cal), "worklog": True}},
                    "docs": {"app-docs": "w/app/docs"}, "groups": {"w": "test"},
                    "worklog": {"repo": "o/worklog", "project": 1}}
        self.env = {"SCRAT_STATE_DIR": os.environ.get("SCRAT_STATE_DIR")}
        os.environ["SCRAT_STATE_DIR"] = str(self.state)

    def tearDown(self):
        for key, value in self.env.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)
        self.tmp.cleanup()

    def project(self):
        return repo_map.Project(top=self.app, key="local/w/app", name="app", org="test", calendar=self.cal)

    def test_state_is_one_answer_per_org_and_day(self):
        self.assertFalse(daily.answered("test", TODAY))
        daily.mark("test", TODAY, "run")
        self.assertTrue(daily.answered("test", TODAY))
        self.assertFalse(daily.answered("other", TODAY))
        self.assertFalse(daily.answered("test", date(2026, 12, 20)))
        daily.mark("other", TODAY, "skip")
        state = json.loads((self.state / "daily-review.json").read_text())
        self.assertEqual((state["test"]["how"], state["other"]["how"]), ("run", "skip"))
        (self.state / "daily-review.json").write_text("not json", encoding="utf-8")
        self.assertFalse(daily.answered("test", TODAY))                 # a bad file asks again, never fails

    def test_items_order_kinds_and_todos(self):
        items, problems = daily.org_items(self.cfg, "test", self.cal, TODAY, TODOS, CLOSED)
        self.assertEqual(problems, [])
        self.assertEqual([(i.when, i.kind, i.ref) for i in items], [
            ("overdue 2026-12-17", "task", "t-aaaa"),
            ("overdue 2026-12-18", "board review", "t-bbbb"),
            ("today", "task", "t-dddd"),
            ("closed 2026-12-18", "docs review", "t-cccc"),
            ("closed 2026-12-19", "closed, comment", "#12"),
            ("", "agent to-do", "#8"),
            ("", "agent to-do", "#9"),
            ("no date", "task", "t-gggg")])
        review = items[1]
        self.assertEqual(review.todo, 7)                                 # one row for the task and its to-do
        self.assertIn('T note 7 "what it found"', review.close)                # a board review: a note, no close
        self.assertIn("T reviews --apply", review.close)
        self.assertEqual(items[0].close, 'T note t-aaaa [--close] "what it found"')
        self.assertEqual(items[5].close, 'T note 8 [--close] "what it found"')
        self.assertEqual((items[3].comment, items[3].close), (11, daily.REVIEW_CLOSE))   # the board change handles it
        self.assertEqual(items[4].close, 'T todos --done 12 "what was done"')
        self.assertIn("Trim the proposal", items[4].text)                 # the last comment of the owner
        self.assertEqual(daily.counts(items), {"overdue": 2, "today": 1, "docs": 1, "comments": 2, "todos": 3,
                                               "no date": 1})
        self.assertNotIn("t-ffff", [i.ref for i in items])               # a later task is not due

    def test_org_todos(self):
        tasks, _ = cal.load(self.cal)
        self.assertEqual([i["number"] for i in daily.org_todos(TODOS, tasks)], [7, 8, 9])
        self.assertEqual([i["number"] for i in daily.org_todos(TODOS, tasks, worklog_org=False)], [7, 8])

    def test_start_lines(self):
        lines = daily.start_lines(self.project(), self.cfg, TODAY, "startup", "scrat tasks")
        self.assertIn("Daily review of the org test", lines[0])
        self.assertIn("2 overdue, 1 today, 1 docs reviews due, 0 closed issues with new comments, 0 agent to-dos, "
                      "in 2 repos", lines[0])
        self.assertIn("scrat tasks --org test daily --skip", "\n".join(lines))
        self.assertIn("/scrat-worklog", "\n".join(lines))
        options = [line for line in lines if line.startswith('- "')]
        self.assertEqual([o.split('"')[1] for o in options], ["Dispatch to a new session (Recommended)",
                                                              "Run /scrat-worklog now", "Ask in the next session",
                                                              "Skip today"])       # the default first; at most 4
        self.assertIn('claude "/scrat-worklog test"', options[0])          # no session tool: the line for a terminal
        self.assertIn("first prompt is /scrat-worklog, do not ask", lines[0])  # the dispatched session runs at once
        self.assertEqual(daily.start_lines(self.project(), self.cfg, TODAY, "compact", "scrat tasks"), [])
        daily.mark("test", TODAY, "skip")
        self.assertEqual(daily.start_lines(self.project(), self.cfg, TODAY, "startup", "scrat tasks"), [])
        self.assertTrue(daily.start_lines(self.project(), self.cfg, date(2026, 12, 20), "resume", "scrat tasks"))

    def test_no_ask_when_nothing_is_due(self):
        (self.cal / "2026-12.md").write_text("# test tasks, 2026-12\n\n## 2026-12-24 Thu\n\n- [ ] app: Later `t-ffff`\n\n"
                                             "## No date\n\n- [ ] app: Some day `t-gggg`\n", encoding="utf-8")
        (self.app / "docs" / "proposals" / "index.md").write_text("# Proposals board\n", encoding="utf-8")
        self.assertEqual(daily.start_lines(self.project(), self.cfg, TODAY, "startup", "scrat tasks"), [])
        skip = repo_map.Project(top=self.app, key="k", name="app", org="skip", calendar=None)
        self.assertEqual(daily.start_lines(skip, self.cfg, TODAY, "startup", "scrat tasks"), [])

    def test_comments_alone_make_an_ask(self):
        (self.cal / "2026-12.md").write_text("# test tasks, 2026-12\n\n## 2026-12-19 Sat\n\n"
                                             "- [x] app: Done today `t-eeee` done 2026-12-19\n", encoding="utf-8")
        (self.app / "docs" / "proposals" / "index.md").write_text("# Proposals board\n", encoding="utf-8")
        self.assertEqual(daily.start_lines(self.project(), self.cfg, TODAY, "startup", "scrat tasks"), [])
        from scrat import todos
        todos.save_closed(CLOSED[1:2])
        lines = daily.start_lines(self.project(), self.cfg, TODAY, "startup", "scrat tasks")
        self.assertIn("1 closed issues with new comments", lines[0])

    def test_table(self):
        items, _ = daily.org_items(self.cfg, "test", self.cal, TODAY, TODOS, CLOSED)
        text = daily.table(self.cfg, "test", TODAY, items, [], [], ["the pull failed"], "scrat tasks")
        self.assertIn("# Daily review: org test, 2026-12-19", text)
        self.assertIn("8 items in 3 repos: 2 overdue, 1 today, 1 docs reviews due, 2 closed issues with new comments, "
                      "3 agent to-dos, 1 with no date.", text)
        self.assertIn("| 4 | closed 2026-12-18 | docs review, comments #11 | app |", text)
        self.assertIn("| 5 | closed 2026-12-19 | closed, comment | app | #12 Done today — owner: Trim the proposal |", text)
        self.assertIn("T = scrat tasks --org test", text)
        self.assertIn("Note: the pull failed", text)
        self.assertIn("| 2 | overdue 2026-12-18 | board review, agent-todo #7 | zed | Board review: A Live one `t-bbbb` |",
                      text)
        self.assertIn("| 6 |  | agent to-do | app | #8 An idea |", text)
        self.assertIn(f"app {self.app}", text)
        self.assertIn("zed (no checkout on this device)", text)
        self.assertIn("gh issue list -R o/worklog", text)
        self.assertIn('Review step: check each task, board review and agent to-do row', text)
        self.assertIn('T note REF --close "the evidence"', text)
        fix = type("Fix", (), {"kind": "move"})()
        self.assertIn("(1 to move)", daily.table(self.cfg, "test", TODAY, items, [fix], [], [], "scrat tasks"))
        self.assertIn("Nothing is due", daily.table(self.cfg, "test", TODAY, [], [], [], [], "scrat tasks"))

    def test_cli_daily_and_skip(self):
        (self.base / "map.toml").write_text(f'[orgs.test]\ncalendar = "{self.cal.as_posix()}"\n\n[docs]\n"app-docs" = "w/app/docs"\n', encoding="utf-8")
        (self.base / "local.toml").write_text(f'work_root = "{(self.base / "work").as_posix()}"\ndevice = "test"\n\n'
                                              '[groups]\nw = "test"\n', encoding="utf-8")
        env = {**os.environ, "SCRAT_MAP": str(self.base / "map.toml"),
               "SCRAT_LOCAL_MAP": str(self.base / "local.toml"), "SCRAT_STATE_DIR": str(self.state)}
        run = lambda *args: subprocess.run([sys.executable, "-m", "scrat", "tasks", "--calendar", str(self.cal), "--org",
                                            "test", "--today", TODAY.isoformat(), "daily", *args],
                                           capture_output=True, text=True, env=env)
        out = run("--skip")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("skipped for 2026-12-19", out.stdout)
        self.assertEqual(daily.load_state()["test"]["how"], "skip")
        out = run()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('| 1 | overdue 2026-12-17 | task | app | Old work `t-aaaa` | T note t-aaaa [--close] "what it found" |',
                      out.stdout)
        self.assertIn("docs review", out.stdout)
        self.assertEqual(daily.load_state()["test"]["how"], "run")


if __name__ == "__main__":
    unittest.main()
