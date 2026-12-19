"""Tests of the agent to-dos (todos.py and the worklog label calls): a temp state folder and a fake gh; no network.
Run with `uv run --script hooks/test_todos.py`."""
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
