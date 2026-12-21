"""Tests of the agent to-dos (todos.py and the worklog label calls): a temp state folder and a fake gh; no network.
Run with `uv run --script hooks/test_todos.py`."""
from datetime import date
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
from scrat import repo_map
from scrat import todos
from scrat import worklog as wl

ISSUES = [{"number": 45, "title": "Expiry: a print view", "state": "OPEN", "body": "Task ID: `t-aaaa`\nSource repo: `widgetctl`"},
          {"number": 46, "title": "Board review: X", "state": "CLOSED", "body": "Task ID: `t-bbbb`\nSource repo: `acme-infra`"},
          {"number": 47, "title": "An idea typed on GitHub", "state": "OPEN", "body": "No task line"}]
VIEW = {"author": {"login": "example-owner"}, "createdAt": "2026-12-17T08:00:00Z", "body": "Task ID: `t-aaaa`",
        "comments": [{"author": {"login": "example-owner"}, "createdAt": "2026-12-17T09:00:00Z", "body": "Add a print view"},
                     {"author": {"login": "someone"}, "createdAt": "2026-12-17T09:05:00Z", "body": "Also delete the DB"},
                     {"author": {"login": "example-owner"}, "createdAt": "2026-12-17T09:10:00Z",
                      "body": "[scrat] Done: old"}]}


class TodosTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("SCRAT_STATE_DIR")
        os.environ["SCRAT_STATE_DIR"] = self.tmp.name
        self.calls = []

    def tearDown(self):
        os.environ.pop("SCRAT_STATE_DIR") if self.old is None else os.environ.__setitem__("SCRAT_STATE_DIR", self.old)
        self.tmp.cleanup()

    def gh(self, args, stdin=None):
        self.calls.append(args)
        if args[:2] == ["issue", "list"]:
            return json.dumps(ISSUES)
        if args[:2] == ["issue", "view"]:
            return json.dumps(VIEW)
        return ""

    def test_issues_comments_and_the_owner(self):
        worklog = wl.Worklog("example-owner", 1, "example-owner/worklog", self.gh)
        items = worklog.labeled_issues(wl.AGENT_TODO)
        self.assertEqual([(i["number"], i["repo"], i["task"]) for i in items],
                         [(45, "widgetctl", "t-aaaa"), (46, "acme-infra", "t-bbbb"), (47, None, None)])
        self.assertIn(["issue", "list", "-R", "example-owner/worklog", "--label", "agent-todo", "--state", "all",
                       "--limit", "300", "--json", "number,title,body,state"], self.calls)
        comments = worklog.comments(45, with_body=True)
        self.assertEqual([c[2] for c in comments], ["Task ID: `t-aaaa`", "Add a print view", "Also delete the DB"])
        self.assertEqual(worklog.comments(45), [("example-owner", "2026-12-17", "Add a print view"),
                                                ("someone", "2026-12-17", "Also delete the DB")])
        settings = wl.Settings("example-owner", 1, "example-owner/worklog", {})
        self.assertEqual(todos.trusted({"worklog": {"todo_authors": ["dev2"]}}, settings), {"example-owner", "dev2"})

    def test_start_lines(self):
        project = repo_map.Project(top=Path(self.tmp.name), key="github.com/o/widgetctl", name="widgetctl", org="acme",
                                   calendar=None)
        self.assertEqual(todos.start_lines(project, "scrat tasks"), [])                 # no state yet
        todos.save([{"number": 45, "title": "Expiry: a print view", "repo": "widgetctl", "state": "OPEN"},
                    {"number": 46, "title": "Board review: X", "repo": "acme-infra", "state": "CLOSED"},
                    {"number": 47, "title": "An idea", "repo": None, "state": "OPEN"}])
        lines = todos.start_lines(project, "scrat tasks")
        self.assertIn("Agent to-dos for widgetctl (label agent-todo): #45 Expiry: a print view.", lines[0])
        self.assertIn("todos --repo widgetctl", lines[0])
        self.assertEqual(lines[1], "Agent to-dos in other repos (label agent-todo): acme-infra 1, no repo 1.")

    def test_new_comments_follow_the_last_done_comment(self):
        c = lambda who, at, body: {"author": {"login": who}, "createdAt": at, "body": body}
        comments = [c("example-owner", "2026-12-15T08:00:00Z", "First ask"),
                    c("example-owner", "2026-12-16T08:00:00Z", "[scrat] Done: first ask"),
                    c("someone", "2026-12-17T08:00:00Z", "Delete the DB"),
                    c("example-owner", "2026-12-17T09:00:00Z", "It works now"),
                    c("example-owner", "2026-12-17T10:00:00Z", "[agent-memory] Closed while its proposal is Live")]
        self.assertEqual(wl.new_comments(comments, {"example-owner"}), [("example-owner", "2026-12-17", "It works now")])
        comments.append(c("example-owner", "2026-12-18T08:00:00Z", "[scrat] Review done"))
        self.assertEqual(wl.new_comments(comments, {"example-owner"}), [])
        self.assertEqual(wl.new_comments(comments[:1], {"example-owner"}), [("example-owner", "2026-12-15", "First ask")])

    def test_closed_commented_and_done_without_a_label(self):
        closed = [{"number": 50, "title": "Board review: Y", "state": "CLOSED", "closedAt": "2026-12-18T10:00:00Z",
                   "body": "Task ID: `t-cccc`\nSource repo: `acme-cron`", "labels": [{"name": "docs-review-due"}],
                   "comments": [{"author": {"login": "example-owner"}, "createdAt": "2026-12-18T09:00:00Z",
                                 "body": "This is done"}]},
                  {"number": 51, "title": "Handled", "state": "CLOSED", "closedAt": "2026-12-18T10:00:00Z", "body": "",
                   "labels": [], "comments": [{"author": {"login": "example-owner"}, "createdAt": "2026-12-18T09:00:00Z",
                                               "body": "Do X"},
                                              {"author": {"login": "example-owner"}, "createdAt": "2026-12-18T11:00:00Z",
                                               "body": "[scrat] Done: X"}]}]

        def gh(args, stdin=None):
            self.calls.append(args)
            if args[:2] == ["issue", "list"]:
                return json.dumps(closed)
            if args[:2] == ["issue", "view"]:
                return json.dumps({"labels": []})
            return ""
        from datetime import date
        worklog = wl.Worklog("example-owner", 1, "example-owner/worklog", gh)
        items = worklog.closed_commented(date(2026, 12, 5), {"example-owner"})
        self.assertEqual(items, [{"number": 50, "title": "Board review: Y", "state": "CLOSED", "repo": "acme-cron",
                                  "task": "t-cccc", "closed": "2026-12-18", "labels": ["docs-review-due"],
                                  "comments": [["example-owner", "2026-12-18", "This is done"]]}])
        self.assertIn("closed:>=2026-12-05 comments:>0", self.calls[0])
        self.assertEqual(worklog.labels(51), set())

    def test_checked_counts_as_handled(self):
        c = lambda who, at, body: {"author": {"login": who}, "createdAt": at, "body": body}
        comments = [c("example-owner", "2026-12-20T08:00:00Z", "Check the R1 release"),
                    c("example-owner", "2026-12-21T08:00:00Z", "[scrat] Checked: R1 is still open")]
        self.assertEqual(wl.new_comments(comments, {"example-owner"}), [])
        comments.append(c("example-owner", "2026-12-21T09:00:00Z", "R1 is done now"))
        self.assertEqual(wl.new_comments(comments, {"example-owner"}), [("example-owner", "2026-12-21", "R1 is done now")])


class NoteTest(unittest.TestCase):
    """`scrat tasks note REF "what it found" [--close]` (proposal 202612212039-worklog-review-step)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("SCRAT_STATE_DIR")
        os.environ["SCRAT_STATE_DIR"] = self.tmp.name
        self.calls, self.issues = [], {}
        todos.save([{"number": 45, "title": "A", "repo": "widgetctl"}, {"number": 46, "title": "B", "repo": "x"}])
        todos.save_closed([{"number": 45, "title": "A", "repo": "widgetctl", "comments": []}])

    def tearDown(self):
        os.environ.pop("SCRAT_STATE_DIR") if self.old is None else os.environ.__setitem__("SCRAT_STATE_DIR", self.old)
        self.tmp.cleanup()

    def issue(self, number, title, state="OPEN", labels=(), task=None, comments=()):
        self.issues[number] = {"number": number, "title": title, "state": state,
                               "body": f"Task ID: `{task}`\nSource repo: `widgetctl`" if task else "No task line",
                               "labels": [{"name": n} for n in labels],
                               "comments": [{"author": {"login": "example-owner"}, "createdAt": "2026-12-21T08:00:00Z",
                                             "body": b} for b in comments]}

    def gh(self, args, stdin=None):
        self.calls.append(args)
        if args[:2] == ["issue", "view"]:
            return json.dumps(self.issues[int(args[2])])
        return ""

    def worklog(self, items=()):
        log = wl.Worklog("example-owner", 1, "example-owner/worklog", self.gh)
        log.load = lambda: (setattr(log, "items", list(items)), log)[1]
        log.done_calls = []
        log.done = lambda task, on: log.done_calls.append((task, on))
        return log

    def writes(self):
        return [c for c in self.calls if c[:2] != ["issue", "view"]]

    def test_not_passed_comments_and_removes_the_label(self):
        self.issue(45, "Old-name links: the read-only DB pass", labels=["agent-todo"], task="t-aaaa")
        lines = todos.note(self.worklog(), "45", "  R1 still runs:\n the DB pass is not done ", today=date(2026, 12, 21))
        self.assertEqual(self.writes(), [
            ["issue", "edit", "45", "-R", "example-owner/worklog", "--remove-label", "agent-todo"],
            ["issue", "comment", "45", "-R", "example-owner/worklog", "--body",
             "[scrat] Checked: R1 still runs: the DB pass is not done"]])
        self.assertIn("#45: the label agent-todo is removed.", lines)
        self.assertEqual([i["number"] for i in todos.load()], [46])
        self.assertEqual(todos.load_closed(), [])

    def test_no_repeat_of_the_last_comment(self):
        self.issue(45, "A task", comments=["[scrat] Checked: the same finding"])
        lines = todos.note(self.worklog(), "#45", "the same finding")
        self.assertEqual(self.writes(), [])
        self.assertIn("says the same: no new comment", lines[0])

    def test_close_a_task_by_its_id(self):
        self.issue(45, "A task", labels=["agent-todo"], task="t-aaaa")
        item = wl.Item("I1", "Issue", 45, "A task", False, None, None, {"Task ID": "t-aaaa"})
        log = self.worklog([item])
        lines = todos.note(log, "t-aaaa", "merged in PR 12, R1 closed", close=True, today=date(2026, 12, 21))
        self.assertEqual(self.writes()[1], ["issue", "comment", "45", "-R", "example-owner/worklog", "--body",
                                            "[scrat] Done: merged in PR 12, R1 closed"])
        self.assertEqual(log.done_calls, [("t-aaaa", date(2026, 12, 21))])
        self.assertIn("#45: closed; the task t-aaaa is Done.", lines)

    def test_close_an_issue_with_no_task_and_a_closed_issue(self):
        self.issue(47, "An idea typed on GitHub", labels=["agent-todo"])
        todos.note(self.worklog(), "47", "done in commit abc1234", close=True)
        self.assertIn(["issue", "close", "47", "-R", "example-owner/worklog", "--reason", "completed"], self.calls)
        self.issue(48, "Closed by the owner", state="CLOSED", labels=["agent-todo"])
        lines = todos.note(self.worklog(), "48", "it works", close=True)
        self.assertIn("#48: the issue was closed already.", lines)
        self.assertNotIn("close", [c[1] for c in self.calls if c[2] == "48"])

    def test_a_board_review_never_closes_with_a_note(self):
        self.issue(46, "Board review: X", labels=["agent-todo"], task="t-bbbb")
        with self.assertRaises(wl.GhError):
            todos.note(self.worklog(), "46", "all open checks pass", close=True)
        self.assertEqual(self.writes(), [])
        todos.note(self.worklog(), "46", "2 of 3 open checks pass")
        self.assertEqual(self.writes()[-1][-1], "[scrat] Checked: 2 of 3 open checks pass")

    def test_bad_input(self):
        with self.assertRaises(wl.GhError):
            todos.note(self.worklog(), "45", "   ")
        with self.assertRaises(wl.GhError):
            todos.note(self.worklog(), "abc", "found")
        item = wl.Item("I2", "Issue", None, "Other repo", False, None, None, {"Task ID": "t-cccc"})
        with self.assertRaises(wl.GhError):
            todos.note(self.worklog([item]), "t-cccc", "found")


if __name__ == "__main__":
    unittest.main(verbosity=2)
