"""Tests of the picks of the monthly design review (monthly_actions.py): temp git repos with a temp remote, and a fake
gh; no GitHub."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scrat import monthly
from scrat import monthly_actions as actions
from scrat import todos
from scrat.worklog import GhError

BOARD = """# Board

## Live, with open checks

| Proposal | Live since | Review on | Open |
| --- | --- | --- | --- |
| [Live](202609020000-live/proposal.md) | 2026-09-02 | 2026-09-09 | x |

## Designs, not built

| Proposal | Status | Open |
| --- | --- | --- |
| [Old one](./202609010000-old/proposal.md) | Proposed | D1 |
| [A file](2026-09-02-file.md) | Draft | none |

## Notes

See [the old one](202609010000-old/proposal.md).
"""
DAY = date(2026, 12, 14)


def git(path, *args):
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.com", *args], check=True,
                   capture_output=True)


class FakeGh:
    def __init__(self):
        self.issues, self.calls, self.fail = {}, [], None

    def add(self, number, body="", state="OPEN", labels=("on-hold",)):
        self.issues[number] = {"number": number, "title": f"Issue {number}", "state": state, "body": body,
                               "labels": [{"name": n} for n in labels], "comments": []}

    def writes(self):
        return [" ".join(c[:2]) for c in self.calls if c[1] not in ("view", "list")]

    def __call__(self, args):
        self.calls.append(args)
        if self.fail == args[1]:
            raise GhError("down")
        if args[:2] == ["label", "list"]:
            return "[]"
        if args[1] == "view":
            return json.dumps(self.issues[int(args[2])])
        if args[1] == "list":
            return json.dumps([i for i in self.issues.values() if i["state"] == "OPEN"])
        if args[:2] == ["issue", "create"]:
            self.add(77, args[args.index("--body") + 1])
            return "https://github.com/owner/app-docs/issues/77\n"
        if args[1] == "comment":
            self.issues[int(args[2])]["comments"].append({"body": args[-1]})
        if args[1] == "close":
            self.issues[int(args[2])]["state"] = "CLOSED"
        return ""


class ActionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.base = Path(os.path.realpath(self.tmp.name))
        remote, self.docs = self.base / "remote.git", self.base / "w" / "app" / "docs"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
        self.docs.parent.mkdir(parents=True)
        subprocess.run(["git", "clone", "-q", str(remote), str(self.docs)], check=True, capture_output=True)
        self.folder = self.docs / "proposals"
        self.old = self.folder / "202609010000-old"
        self.old.mkdir(parents=True)
        self.board = self.folder / "index.md"
        self.board.write_bytes(BOARD.encode())
        (self.old / "proposal.md").write_bytes(b"# Old\n\n## Goal\n\nPrint a [label](x.md).\n\n1. Again.\n\n## Design\n\nx\n")
        (self.folder / "2026-09-02-file.md").write_bytes(b"# File\n\nSome text.\n")
        git(self.docs, "config", "core.autocrlf", "false")
        git(self.docs, "checkout", "-q", "-B", "main")
        self.push("first")
        self.cfg = {"work_root": str(self.base), "groups": {"w": "test"}, "docs": {"app-docs": "w/app/docs"}}
        self.env = os.environ.get("SCRAT_STATE_DIR")
        os.environ["SCRAT_STATE_DIR"] = str(self.base / "state")
        self.gh = FakeGh()

    def tearDown(self):
        os.environ.pop("SCRAT_STATE_DIR") if self.env is None else os.environ.__setitem__("SCRAT_STATE_DIR", self.env)
        self.tmp.cleanup()

    def push(self, text):
        git(self.docs, "add", "-A")
        git(self.docs, "commit", "-q", "-m", text)
        git(self.docs, "push", "-q", "-u", "origin", "main")

    def run_action(self, kind, *refs, apply=False, day=DAY):
        return "\n".join(actions.run(kind, self.cfg, "test", "owner", refs, day, apply, self.gh))

    def refused(self, text, kind, *refs):
        with self.assertRaisesRegex(GhError, text):
            self.run_action(kind, *refs, apply=True)
        self.assertEqual(self.gh.writes(), [])
        self.assertTrue(self.old.is_dir())

    def test_extend_starts_the_date_again(self):
        self.gh.add(4)
        todos.save([{"org": "test", "repo": "app-docs", "number": 4, "since": "2026-09-01", "until": "2026-12-01"}],
                   monthly.NAME)
        self.assertIn("Nothing changed", self.run_action("extend", "app#4"))
        self.assertEqual(self.gh.writes(), [])
        self.assertIn("Extended app-docs#4 to 2027-03-14", self.run_action("extend", "app#4", apply=True))
        self.assertEqual(self.gh.issues[4]["comments"], [{"body": "[scrat] Keep until 2027-03-14"}])
        self.assertEqual(monthly.expired("test", date(2027, 2, 14)), [])
        self.run_action("extend", "app#4", apply=True)
        self.assertEqual(len(self.gh.issues[4]["comments"]), 1)                 # a second run posts nothing new

    def test_remove_closes_and_the_label_leaves(self):
        self.gh.add(4)
        todos.save([{"org": "test", "repo": "app-docs", "number": 4}, {"org": "o", "repo": "x", "number": 4}], monthly.NAME)
        self.run_action("remove", "app-docs#4")
        self.assertEqual(self.gh.writes(), [])
        self.run_action("remove", "app-docs#4", apply=True)
        self.assertEqual(self.gh.writes(), ["issue comment", "issue close", "issue edit"])
        self.assertIn("not planned", self.gh.calls[-2])
        self.assertEqual([i["repo"] for i in todos.load(monthly.NAME)], ["x"])

    def test_remove_ends_a_run_that_stopped(self):
        self.gh.add(4, state="CLOSED")
        self.run_action("remove", "app#4", apply=True)
        self.assertEqual(self.gh.writes(), ["issue edit"])

    def test_a_bad_item_stops_all_before_a_change(self):
        self.gh.add(4)
        self.gh.add(5, labels=("bug",))
        self.gh.add(6, state="CLOSED")
        self.refused("app-docs#5 has no label", "remove", "app#4", "app#5")
        self.refused("app-docs#6 is closed", "extend", "app#4", "app#6")
        self.refused("not a docs repo", "remove", "other#4")
        self.refused("Give REPO#N", "extend", "app/4")

    def test_hold_plan_changes_nothing(self):
        text = self.run_action("hold", "app/202609010000-old")
        self.assertIn("Plan: hold app-docs/202609010000-old: a new issue", text)
        self.assertIn(f"{self.board}:18", text)                                 # the other link, not the row
        self.assertNotIn(f"{self.board}:13", text)
        self.assertEqual((self.gh.writes(), self.board.read_text(encoding="utf-8")), ([], BOARD))
        self.assertTrue(self.old.is_dir())

    def test_hold_makes_the_issue_and_git_restores_the_files(self):
        self.run_action("hold", "app/202609010000-old", "app/2026-09-02-file.md", apply=True)
        self.assertFalse(self.old.exists() or (self.folder / "2026-09-02-file.md").exists())
        self.assertEqual(self.board.read_text(encoding="utf-8"),
                         "".join(l for l in BOARD.splitlines(True) if not l.startswith(("| [Old", "| [A file"))))
        create = next(c for c in self.gh.calls if c[:2] == ["issue", "create"])
        self.assertEqual(create[create.index("--title") + 1], "[2026] Old one")
        body = create[create.index("--body") + 1]
        self.assertIn("## Goal (from the proposal)\n\nPrint a label.\n\n1. Again.\n\n## After", body)
        self.assertIn("- Board, open items: D1", body)
        hold = monthly.parse_hold({"number": 1, "title": "t", "body": body}, "app-docs", "test", set())
        self.assertEqual((hold["since"], hold["until"], hold["about"]), ("2026-12-14", "2027-03-14", "Print a label."))
        self.assertEqual(todos.load(monthly.NAME)[0]["repo"], "app-docs")
        git(self.docs, *body.split("`git ")[1].split("`")[0].split())           # the restore command of the issue
        self.assertTrue((self.old / "proposal.md").is_file())

    def test_hold_keeps_other_board_edits_and_uses_an_open_issue(self):
        self.gh.fail = "create"
        with self.assertRaises(GhError):
            self.run_action("hold", "app/202609010000-old", apply=True)
        self.assertTrue(self.old.is_dir())                                       # no issue: no file leaves
        self.gh.fail = None
        self.gh.add(9, "https://github.com/owner/app-docs/tree/abcdef1/proposals/202609010000-old (x)")
        self.gh.add(8, "https://github.com/owner/app-docs/tree/abcdef1/proposals/202609010000-old-2")
        self.board.write_bytes((BOARD + "\nA local edit.\n").encode())
        self.gh.calls.clear()
        self.assertIn("app-docs#9", self.run_action("hold", "app/202609010000-old", apply=True))
        self.assertEqual(self.gh.writes(), [])
        self.assertIn("A local edit.", self.board.read_text(encoding="utf-8"))

    def test_hold_refuses_what_git_cannot_give_back(self):
        self.refused("0 rows", "hold", "app/202609020000-live")                  # a Live row is not a design
        self.refused("Give REPO/PROPOSAL", "hold", "app/../x")
        note = self.old / "note.md"
        note.write_text("x", encoding="utf-8")
        self.refused("files that git does not hold", "hold", "app/202609010000-old")
        git(self.docs, "add", "-A")
        git(self.docs, "commit", "-q", "-m", "local")
        self.refused("not on GitHub", "hold", "app/202609010000-old")            # committed, not pushed
        git(self.docs, "push", "-q")
        git(self.docs, "reset", "-q", "--hard", "HEAD~1")
        self.refused("behind GitHub", "hold", "app/202609010000-old")

    def test_cli_options(self):
        (self.base / "none.toml").write_text("", encoding="utf-8")                # a home with no worklog
        env = {**os.environ, "SCRAT_MAP": str(self.base / "none.toml"), "SCRAT_LOCAL_MAP": str(self.base / "none2.toml")}
        run = lambda *args: subprocess.run([sys.executable, "-m", "scrat", "tasks", "--calendar", str(self.base), "--org",
                                            "test", "daily", *args], capture_output=True, text=True, env=env)
        self.assertIn("--apply needs", run("--apply").stderr)
        self.assertIn("no GitHub worklog", run("--extend", "app#1").stderr)
        self.assertIn("not allowed with", run("--skip", "--remove", "app#1").stderr)


if __name__ == "__main__":
    unittest.main()
