"""Tests of the GitHub worklog with a fake `gh`. Temp folders only, no network: run with
`uv run --script hooks/test_worklog.py`."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
from scrat import calendar_md as cal
from scrat import worklog as wl

TODAY = date(2026, 12, 14)
SELECT = {"Status": ["Todo", "In Progress", "Done"], "Org": ["acme", "personal"], "Source repo": ["acme-infra"],
          "Kind": ["Review", "Task"]}
TYPES = {"Date": "DATE", "Done on": "DATE", "Time": "TEXT", "Task ID": "TEXT"}
FIELDS = ([{"id": f"F-{n}", "name": n, "dataType": "SINGLE_SELECT",
            "options": [{"id": f"O-{n}-{o}", "name": o, "color": "GRAY", "description": ""} for o in opts]}
           for n, opts in SELECT.items()] + [{"id": f"F-{n}", "name": n, "dataType": t} for n, t in TYPES.items()])


def node(number, title, kind="Issue", state="OPEN", reason=None, closed_at=None, **values):
    content = {"__typename": kind, "id": f"C{number}", "title": title}
    if kind == "Issue":
        content.update(number=number, state=state, stateReason=reason, closedAt=closed_at)
    names = {"Done_on": "Done on", "Task_ID": "Task ID", "Source_repo": "Source repo"}
    out = []
    for key, value in values.items():
        name = names.get(key, key)
        slot = "date" if TYPES.get(name) == "DATE" else "name" if name in SELECT else "text"
        out.append({slot: value, "field": {"name": name}})
    return {"id": f"I{number}", "isArchived": False, "content": content, "fieldValues": {"nodes": out}}


class FakeGh:
    def __init__(self, nodes=(), close_fails=False):
        self.nodes, self.calls, self.number, self.close_fails = list(nodes), [], 100, close_fails

    def __call__(self, args, stdin=None):
        self.calls.append((args, stdin))
        if args[:2] == ["api", "graphql"]:
            body = json.loads(stdin)
            if body["query"].lstrip().startswith("query"):
                items = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": self.nodes}
                return json.dumps({"data": {"repositoryOwner": {"projectV2": {
                    "id": "P", "fields": {"nodes": FIELDS}, "items": items}}}})
            if "updateProjectV2Field(" in body["query"]:
                options = [{**o, "id": o.get("id") or f"new-{o['name']}"} for o in body["variables"]["o"]]
                return json.dumps({"data": {"updateProjectV2Field": {"projectV2Field": {"options": options}}}})
            return json.dumps({"data": {}})
        if args[:2] == ["issue", "create"]:
            self.number += 1
            return f"https://github.com/o/worklog/issues/{self.number}\n"
        if args[:2] == ["project", "item-add"]:
            return json.dumps({"id": f"I{self.number}"})
        if args[:2] == ["issue", "close"] and self.close_fails:
            raise wl.GhError("GraphQL: Could not close the issue. (closeIssue)")
        if args[:2] == ["issue", "view"]:
            return "CLOSED\n"
        return ""

    def run(self, verb):
        return [args for args, _ in self.calls if args[:2] == verb]

    def mutations(self):
        bodies = [json.loads(s) for a, s in self.calls if a[:2] == ["api", "graphql"]]
        return [b for b in bodies if b["query"].lstrip().startswith("mutation")]


def complete_nodes():
    return [node(1, "Renew the certs", Org="acme", Source_repo="acme-infra", Date="2026-12-14", Task_ID="t-aaaa",
                 Status="Todo", Kind="Task"),
            node(2, "Ship it", state="CLOSED", reason="COMPLETED", closed_at="2026-12-13T05:00:00Z", Org="acme",
                 Source_repo="acme-infra", Date="2026-12-10", Task_ID="t-bbbb", Status="Done", Done_on="2026-12-13"),
            node(3, "Call at nine", Org="acme", Source_repo="acme-infra", Date="2026-12-14", Time="09:00",
                 Task_ID="t-cccc", Status="Todo")]


class WorklogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.orgs = {"acme": self.root / "acme", "personal": self.root / "personal"}

    def tearDown(self):
        self.tmp.cleanup()

    def worklog(self, gh):
        return wl.Worklog("o", 1, "o/worklog", gh=gh)

    def test_settings(self):
        cfg = {"worklog": {"repo": "o/worklog", "project": 1},
               "orgs": {"acme": {"calendar": "k/acme", "worklog": True}, "dl": {"calendar": "tasks.local/dl"}}}
        s = wl.settings(cfg, self.root)
        self.assertEqual((s.owner, s.number, s.repo, list(s.orgs)), ("o", 1, "o/worklog", ["acme"]))
        self.assertIsNone(wl.settings({"orgs": cfg["orgs"]}, self.root))

    def test_pull_writes_the_copy_and_repairs_items(self):
        gh = FakeGh([
            node(1, "Renew the certs", Org="acme", Source_repo="acme-infra", Date="2026-12-14", Task_ID="t-aaaa",
                 Status="Todo"),
            node(2, "Ship it", state="CLOSED", reason="COMPLETED", closed_at="2026-12-13T05:00:00Z", Org="acme",
                 Source_repo="acme-infra", Date="2026-12-10", Task_ID="t-bbbb", Status="Todo"),
            node(3, "Made on the board", Org="personal", Source_repo="agent-memory"),
            node(4, "Not needed", state="CLOSED", reason="NOT_PLANNED", Org="acme", Task_ID="t-dddd"),
            node(5, "Reopened `code` text", reason="REOPENED", Org="acme", Date="2026-12-14", Time="09:30", Task_ID="t-eeee",
                 Status="Done", Done_on="2026-12-01"),
            node(6, "A draft", kind="DraftIssue", Org="acme", Status="Done", Task_ID="t-ffff", Date="2026-11-30"),
            node(7, "Other employer", Org="otherco", Task_ID="t-gggg")])
        changed, problems, count = wl.pull(self.worklog(gh), self.orgs, TODAY)
        self.assertEqual(count, 7)
        self.assertEqual(len(problems), 1)
        self.assertIn("otherco", problems[0])
        december = (self.root / "acme" / "2026-12.md").read_text()
        self.assertIn("- [ ] acme-infra: Renew the certs `t-aaaa`", december)
        self.assertIn("- [x] acme-infra: Ship it `t-bbbb` done 2026-12-13", december)
        self.assertIn("- [ ] 09:30 worklog: Reopened 'code' text `t-eeee`", december)
        self.assertNotIn("t-dddd", december)
        self.assertIn("- [x] worklog: A draft `t-ffff` done 2026-12-14", (self.root / "acme" / "2026-11.md").read_text())
        personal = (self.root / "personal" / "2026-12.md").read_text()
        self.assertIn("## No date\n\n- [ ] agent-memory: Made on the board `t-", personal)
        for folder in self.orgs.values():
            self.assertEqual(cal.load(folder)[1], [])
        fixes = [m["variables"] for m in gh.mutations()]
        self.assertTrue(any(v.get("i") == "I2" and {"singleSelectOptionId": "O-Status-Done"} in v.values()
                            for v in fixes))                                   # closed: Status Done
        self.assertTrue(any(v.get("i") == "I5" and {"singleSelectOptionId": "O-Status-Todo"} in v.values()
                            for v in fixes))                                   # reopened: Status Todo
        self.assertTrue(any(v.get("i") == "I3" and any("text" in x for x in v.values() if isinstance(x, dict))
                            for v in fixes))                                   # a new task ID

    def test_an_issue_of_another_repo_has_no_number(self):
        other = node(33, "Board review: an old review", state="CLOSED", reason="COMPLETED", Task_ID="t-oldr")
        other["content"]["repository"] = {"nameWithOwner": "acme/old-worklog"}
        mine = node(33, "A task of the new repo", Task_ID="t-newt")
        mine["content"]["repository"] = {"nameWithOwner": "Acme/New-Worklog"}
        self.assertIsNone(wl.parse_item(other, "acme/new-worklog").number)        # never #33 of the new repo
        self.assertEqual(wl.parse_item(mine, "acme/new-worklog").number, 33)       # the same repo, any case
        self.assertEqual(wl.parse_item(other).number, 33)                           # no repo given: as before
        self.assertEqual(wl.parse_item(node(7, "No repo field")).number, 7)

    def test_an_open_issue_with_status_done_waits_for_the_close(self):
        item = wl.parse_item(node(9, "Dragged to Done", Org="acme", Task_ID="t-hhhh", Status="Done"))
        self.assertEqual(wl.repairs(item, TODAY, set()), {})                     # GitHub closes it soon
        self.assertFalse(wl.is_done(item))

    def test_two_pulls_write_the_same_files(self):
        gh = FakeGh(complete_nodes())
        first, problems, _ = wl.pull(self.worklog(gh), self.orgs, TODAY)
        self.assertEqual(problems, [])
        self.assertEqual([p.name for p in first], ["2026-12.md"])
        text = (self.root / "acme" / "2026-12.md").read_text()
        self.assertLess(text.index("Renew the certs"), text.index("09:00"))   # no time first, then by time
        second, _, _ = wl.pull(self.worklog(gh), self.orgs, TODAY)
        self.assertEqual(second, [])
        self.assertEqual(gh.mutations(), [])

    def test_an_empty_project_keeps_the_copy(self):
        folder = self.orgs["acme"]
        folder.mkdir()
        (folder / "2026-12.md").write_text("# acme tasks\n\n## 2026-12-14 Mon\n\n- [ ] acme-infra: Keep me `t-kkkk`\n", encoding="utf-8")
        changed, problems, _ = wl.pull(self.worklog(FakeGh()), {"acme": folder}, TODAY)
        self.assertEqual(changed, [])
        self.assertIn("is kept", problems[0])
        self.assertIn("Keep me", (folder / "2026-12.md").read_text())

    def test_old_month_files_go(self):
        folder = self.orgs["acme"]
        folder.mkdir()
        (folder / "2026-10.md").write_text("# old\n", encoding="utf-8")
        (folder / "notes.md").write_text("# not a month file\n", encoding="utf-8")
        changed, _, _ = wl.pull(self.worklog(FakeGh(complete_nodes())), {"acme": folder}, TODAY)
        self.assertIn(folder / "2026-10.md", changed)
        self.assertFalse((folder / "2026-10.md").exists())
        self.assertTrue((folder / "notes.md").exists())

    def test_migrate_adds_only_missing_tasks(self):
        folder = self.root / "md"
        folder.mkdir()
        (folder / "2026-12.md").write_text("\n".join([
            "# acme tasks", "", "## 2026-12-10 Thu", "",
            "- [x] acme-infra: Ship it `t-bbbb` done 2026-12-13",
            "- [ ] acme-infra: Board review: A design `t-rrrr`", "", "## 2026-12-14 Mon", "",
            "- [ ] acme-infra: Renew the certs `t-aaaa`", ""]), encoding="utf-8")
        gh = FakeGh([node(1, "Renew the certs", Org="acme", Task_ID="t-aaaa")])
        lines = []
        self.assertEqual(wl.migrate(self.worklog(gh), "acme", folder, {}, dry_run=True, log=lines.append), 2)
        self.assertEqual(gh.run(["issue", "create"]), [])
        self.assertEqual(len(lines), 2)
        self.assertEqual(wl.migrate(self.worklog(gh), "acme", folder, {}, pause=0, log=lines.append), 2)
        creates = gh.run(["issue", "create"])
        self.assertEqual([a[a.index("--title") + 1] for a in creates], ["Ship it", "Board review: A design"])
        self.assertEqual(len(gh.run(["issue", "close"])), 1)
        self.assertEqual(gh.run(["issue", "close"])[0][2:4], ["101", "-R"])       # closed before the fields
        values = [m["variables"] for m in gh.mutations()]
        self.assertIn({"date": "2026-12-13"}, values[0].values())               # Done on of t-bbbb
        self.assertIn({"singleSelectOptionId": "O-Kind-Review"}, values[1].values())
        body = next(s for a, s in gh.calls if a[:2] == ["issue", "create"])
        self.assertIn("Task ID: `t-bbbb`", body)

    def test_a_new_option_keeps_the_ids_of_the_others(self):
        gh = FakeGh()
        worklog = self.worklog(gh).load()
        option = worklog.option(worklog.fields["Source repo"], "billing-app")
        self.assertEqual(option, "new-billing-app")
        sent = gh.mutations()[0]["variables"]["o"]
        self.assertEqual(sent[0]["id"], "O-Source repo-acme-infra")
        self.assertEqual(worklog.option(worklog.fields["Source repo"], "billing-app"), "new-billing-app")
        self.assertEqual(len(gh.mutations()), 1)

    def test_done_and_move(self):
        gh = FakeGh(complete_nodes())
        worklog = self.worklog(gh).load()
        worklog.done("t-aaaa", TODAY)
        self.assertEqual(gh.run(["issue", "close"])[0][2:5], ["1", "-R", "o/worklog"])
        worklog.move("t-cccc", None, None)
        query = gh.mutations()[-1]["query"]
        self.assertEqual(query.count("clearProjectV2ItemFieldValue"), 2)         # Date and Time cleared
        with self.assertRaises(wl.GhError):
            worklog.done("t-zzzz", TODAY)

    def test_a_close_that_github_already_did_is_not_an_error(self):
        gh = FakeGh(complete_nodes(), close_fails=True)
        self.worklog(gh).load().done("t-aaaa", TODAY)
        self.assertEqual(len(gh.run(["issue", "view"])), 1)

    def test_proposal_link(self):
        docs = self.root / "x" / "docs"
        (docs / "proposals").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(docs)], check=True)
        subprocess.run(["git", "-C", str(docs), "remote", "add", "origin", "https://github.com/me/x-docs.git"],
                       check=True)
        (docs / "proposals" / "index.md").write_text(
            "| [A long design title that the task cuts](./202612010000-long/proposal.md) | 2026-12-01 |\n", encoding="utf-8")
        cfg = {"work_root": str(self.root), "docs": {"x-docs": "x/docs"}}
        link = wl.proposal_link(cfg, "x", "Board review: A long design title that…")
        self.assertEqual(link, "https://github.com/me/x-docs/blob/HEAD/proposals/202612010000-long/proposal.md")
        self.assertIsNone(wl.proposal_link(cfg, "x", "Board review: Another title"))
        self.assertIsNone(wl.proposal_link(cfg, "y", "Board review: A long design title that…"))

    def test_stamp_background_and_note(self):
        os.environ["SCRAT_STATE_DIR"] = str(self.root / "state")
        try:
            os.environ["SCRAT_NO_PULL"] = "1"
            self.assertFalse(wl.start_background_pull(self.root))
            del os.environ["SCRAT_NO_PULL"]
            wl.write_stamp(started=time.time())
            self.assertFalse(wl.start_background_pull(self.root))  # a pull started less than 10 min ago
            self.assertIsNone(wl.copy_note())
            wl.write_stamp(ok=False, error="HTTP 401")
            self.assertIn("HTTP 401). Run scrat tasks pull.", wl.copy_note())
            self.assertIn('Run scrat --home "/h" tasks pull.', wl.copy_note(cli='scrat --home "/h" tasks'))
            wl.write_stamp(ok=True, error="", pulled=time.time() - 2 * 86400)
            self.assertIn("The task copy is from", wl.copy_note())
        finally:
            os.environ.pop("SCRAT_STATE_DIR", None)
            os.environ.pop("SCRAT_NO_PULL", None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
