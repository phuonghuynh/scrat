"""Tests of the monthly design review (monthly.py) and its place in the daily review: temp boards, a temp state folder
and a fake gh; no GitHub."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scrat import daily
from scrat import monthly
from scrat import repo_map
from scrat import todos

BOARD = """# Board

## Designs, not built

| Proposal | Status | Build on | Open |
| --- | --- | --- | --- |
| [Old one](./202609010000-old/proposal.md) | Proposed | | a |
| [Two months](./202610140000-two/proposal.md) | Proposed | | b |
| [Planned](./202609010000-planned/proposal.md) | Approved | 2027-01-10 | c |
"""
PROPOSAL = "# Old one\n\nStatus: Design, 2026-09-01.\n\n## Goal\n\n1. Print a [lost label](x.md) again\n   from the order | page.\n\nMore.\n"
BODY = ("**On hold since 2026-12-13.** The owner's rule.\n\n- Written: 2026-09-09\n- The proposal at its last commit: "
        "https://github.com/o/app-docs/tree/abc1234567/proposals/x (proposal)\n\n## Goal (from the proposal)\n\n"
        "- Merge two records.\n\n## Yearly check\n\nRead this.\n")
DAY = date(2026, 12, 14)


def issue(number=1, body=BODY, comments=(), created="2026-12-20T01:00:00Z"):
    return {"number": number, "title": "[2026] Patient merge", "body": body, "createdAt": created,
            "url": f"https://github.com/o/app-docs/issues/{number}",
            "comments": [{"author": {"login": who}, "body": text} for who, text in comments]}


def parse(**kwargs):
    return monthly.parse_hold(issue(**kwargs), "app-docs", "test", {"owner"})


class HoldTest(unittest.TestCase):
    def test_hold_date_end_ref_and_about(self):
        hold = parse()
        self.assertEqual((hold["since"], hold["until"]), ("2026-12-13", "2027-03-13"))
        self.assertEqual(hold["ref"], "[abc1234](https://github.com/o/app-docs/tree/abc1234567/proposals/x)")
        self.assertEqual(parse(body="Restore: `git checkout abc1234567 -- proposals/x`")["ref"], "abc1234")
        self.assertEqual(parse(body="nothing")["ref"], "")
        self.assertEqual((hold["title"], hold["about"]), ("Patient merge", "Merge two records."))

    def test_month_end_and_no_hold_date(self):
        self.assertEqual(parse(body="On hold since 2026-11-30")["until"], "2027-02-28")
        self.assertEqual(parse(body="no date")["since"], "2026-12-20")         # the creation date
        self.assertEqual(parse(body="On hold since 2026-13-40")["since"], "2026-12-20")

    def test_only_a_trusted_keep_extends_and_the_last_one_wins(self):
        self.assertEqual(parse(comments=[("stranger", "[scrat] Keep until 2030-01-01")])["until"], "2027-03-13")
        self.assertEqual(parse(comments=[("owner", "[scrat] Keep until 2027-06-14"),
                                         ("owner", "[scrat] Keep until 2027-09-14"),
                                         ("owner", "I said Keep until 2031-01-01")])["until"], "2027-09-14")


class AboutTest(unittest.TestCase):
    def test_goal_then_fallback(self):
        self.assertEqual(monthly.about(PROPOSAL), "Print a lost label again from the order / page.")
        self.assertEqual(monthly.about("# T\n\n**Status:** Draft\nmore status\n\n| a |\n| - |\n\nThe *real* text.\n\nNo."),
                         "The real text.")
        self.assertEqual(monthly.about("# T\n\n## Goal\n\n## Design\n\nOther text.\n"), "Other text.")
        self.assertEqual(monthly.about("# T\n\n- Written: 2026-09-28\n- Board: x\n\nRelated: y.\n\nThe text.\n"), "The text.")
        self.assertEqual(monthly.about("# T\n\n```\ncode\n```\n"), "")
        self.assertLessEqual(len(monthly.about("word " * 99)), monthly.ABOUT)


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(os.path.realpath(self.tmp.name))
        for group in ("w", "x"):
            folder = self.base / group / "app" / "docs" / "proposals"
            (folder / "202609010000-old").mkdir(parents=True)
            (folder / "index.md").write_text(BOARD, encoding="utf-8")
            (folder / "202609010000-old" / "proposal.md").write_text(PROPOSAL, encoding="utf-8")
        self.cal = self.base / "cal"
        self.cal.mkdir()
        self.cfg = {"work_root": str(self.base), "groups": {"w": "test", "x": "other"},
                    "orgs": {"test": {"calendar": str(self.cal), "worklog": True}},
                    "docs": {"app-docs": "w/app/docs", "b-docs": "w/b/docs", "x-docs": "x/app/docs"}}
        self.old = os.environ.get("SCRAT_STATE_DIR")
        os.environ["SCRAT_STATE_DIR"] = str(self.base / "state")

    def tearDown(self):
        os.environ.pop("SCRAT_STATE_DIR") if self.old is None else os.environ.__setitem__("SCRAT_STATE_DIR", self.old)
        self.tmp.cleanup()

    def refresh(self, fail=()):
        def gh(args):
            repo = args[args.index("-R") + 1]
            if repo in fail:
                raise RuntimeError("down")
            return json.dumps([issue()] if repo == "owner/app-docs" else [])
        return monthly.refresh(self.cfg, "test", "owner", {"owner"}, gh)

    def test_org_of_repos_win_over_groups(self):
        cfg = {"repos": {"w/app": "special"}, "groups": {"w": "test"}}
        self.assertEqual((monthly.org_of(cfg, "w/app/docs"), monthly.org_of(cfg, "w/b/docs"), monthly.org_of(cfg, "z/b")),
                         ("special", "test", None))

    def test_designs_to_decide_of_the_org_only(self):
        self.assertEqual([(n, d.title) for n, _, d in monthly.to_decide(self.cfg, "test", DAY)], [("app-docs", "Old one")])
        self.assertEqual(monthly.to_decide(self.cfg, "test", date(2026, 12, 13)), [])

    def test_refresh_keeps_other_orgs_and_failed_repos(self):
        todos.save([{"org": "other", "repo": "x-docs", "number": 5}], monthly.NAME)
        self.assertEqual(self.refresh(), [])
        self.assertEqual(sorted(i["number"] for i in todos.load(monthly.NAME)), [1, 5])
        notes = self.refresh(fail={"owner/app-docs"})
        self.assertIn("app-docs: RuntimeError: down", notes[0])
        self.assertEqual(sorted(i["number"] for i in todos.load(monthly.NAME)), [1, 5])

    def test_expired_from_the_first_14th_after_the_end(self):
        self.refresh()
        self.assertEqual(monthly.expired("test", date(2027, 2, 28)), [])
        self.assertEqual(monthly.expired("test", date(2027, 3, 13)), [])       # before the 14th
        self.assertEqual([i["number"] for i in monthly.expired("test", date(2027, 3, 14))], [1])

    def test_tables(self):
        self.refresh()
        self.assertEqual(monthly.tables(self.cfg, "test", date(2027, 3, 13)), [])
        text = "\n".join(monthly.tables(self.cfg, "test", date(2027, 3, 14)))
        link = (self.base / "w/app/docs/proposals/202609010000-old/proposal.md").as_posix()
        self.assertIn(f"| D1 | app | [Old one]({link}) | Print a lost label again from the order / page. | 2026-09-01 |  |", text)
        self.assertIn("| H1 | [app#1](https://github.com/o/app-docs/issues/1) | Patient merge | Merge two records. | 2026-12-13 | [abc1234](https://github.com/o/"
                      "app-docs/tree/abc1234567/proposals/x) |", text)
        self.assertIn("extend to 2027-06-14", text)
        self.assertNotIn("yearly check", text)
        january = "\n".join(monthly.tables(self.cfg, "test", date(2027, 1, 14)))
        self.assertIn("yearly check of all 1 on-hold designs: app-docs 1", january)
        self.assertNotIn("expired", january)

    def test_the_ask_and_the_daily_table(self):
        project = repo_map.Project(top=self.base, key="k", name="app", org="test", calendar=self.cal)
        self.assertEqual(daily.start_lines(project, self.cfg, date(2026, 12, 13), "startup", "T"), [])
        lines = daily.start_lines(project, self.cfg, DAY, "startup", "T")      # designs alone make an ask
        self.assertIn("monthly design review: 1 designs to decide, 0 expired on-hold designs", lines[0])
        text = daily.table(self.cfg, "test", DAY, [], [], [], [], "T")
        self.assertIn("No task is due.", text)
        self.assertIn("## Designs to decide", text)
        self.assertIn("Nothing is due.", daily.table(self.cfg, "test", date(2026, 12, 13), [], [], [], [], "T"))

    def test_the_hook_has_no_block_of_its_own(self):
        subprocess.run(["git", "-C", str(self.base / "w" / "app"), "init", "-q"], check=True)
        (self.base / "map.toml").write_text(
            f'[orgs.test]\ncalendar = "{self.cal.as_posix()}"\n\n[docs]\n"app-docs" = "w/app/docs"\n', encoding="utf-8")
        (self.base / "local.toml").write_text(
            f'work_root = "{self.base.as_posix()}"\ndevice = "t"\n\n[groups]\nw = "test"\n', encoding="utf-8")
        env = {**os.environ, "SCRAT_TODAY": "2026-12-15", "SCRAT_LOG_DIR": str(self.base / "logs"), "SCRAT_NO_PULL": "1",
               "SCRAT_NO_SYNC": "1", "SCRAT_HOME": str(self.base / "home"), "SCRAT_MAP": str(self.base / "map.toml"),
               "SCRAT_LOCAL_MAP": str(self.base / "local.toml"), "CLAUDE_CONFIG_DIR": str(self.base / "claude")}
        out = subprocess.run([sys.executable, "-m", "scrat", "hook", "start"], capture_output=True, text=True, env=env,
                             input=json.dumps({"cwd": str(self.base / "w" / "app"), "source": "startup", "session_id": "s"}))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("monthly design review: 1 designs to decide", out.stdout)
        self.assertNotIn("Designs to decide (", out.stdout)


if __name__ == "__main__":
    unittest.main()
