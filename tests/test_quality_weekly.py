"""Tests of the weekly command of the memory quality loop: the step runner, the numbers of each step, the
worklog tasks and the run streak. Temp folders, fake steps and a fake scrat tasks only: no Docker, no network, no
GitHub. Run with `python -m unittest tests.test_quality_weekly`."""
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
from scrat import quality_weekly as qw

REPORT = """# Recall report, 2026-12-11 to 2026-12-18

Devices: laptop1 (10 events).

## Fix first

- acme/box.md (memory): 1 stale (last: the port moved)
- docs/a.md (d-docs): 1 wrong

## Remove from the start context

None.

## All paths

| Repo | Path |
| --- | --- |
| memory | acme/box.md |"""


class StepsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_next_quarter(self):
        self.assertEqual(qw.next_quarter(date(2026, 12, 18)), date(2027, 1, 1))
        self.assertEqual(qw.next_quarter(date(2027, 3, 31)), date(2027, 4, 1))
        self.assertEqual(qw.next_quarter(date(2027, 4, 1)), date(2027, 7, 1))

    def test_eval_numbers(self):
        results = self.root / "results.md"
        self.assertIsNone(qw.last_recall(results))
        results.write_text("| Date | Knowledge | BM | Cases | recall@5 | MRR |\n| --- |\n"
                           "| 2026-12-18 | abc | 1.1.0 | 20 | 1.0 | 0.867 |\n")
        self.assertEqual(qw.last_recall(results), 1.0)
        text = "# Search tests\n20 cases: recall@5 0.9, MRR 0.8, search median 40 ms."
        out, facts = qw.eval_step(lambda: text, 1.0)
        self.assertEqual(facts, {"recall_at_5": 0.9, "mrr": 0.8, "recall_drop": "1.0 to 0.9"})
        self.assertIn("recall@5 fell from 1.0 to 0.9", out)
        self.assertNotIn("recall_drop", qw.eval_step(lambda: text, 0.9)[1])

    def test_report_and_judge_numbers(self):
        text, facts = qw.report_step(REPORT)
        self.assertEqual(facts, {"fix_first": 2})
        self.assertNotIn("| memory | acme/box.md |", text)                  # the table of all paths stays out
        self.assertIn("scrat recall-report", text)
        self.assertEqual(qw.report_step(REPORT.replace("- acme/box.md (memory): 1 stale (last: the port moved)\n"
                                                       "- docs/a.md (d-docs): 1 wrong", "None."))[1],
                         {"fix_first": 0})
        _, facts = qw.judge_step("The judge agrees with the agents on 3 of 4 verdicts; the rule decided 2. "
                                 "The gate passed for this model and prompt: the number counts.")
        self.assertEqual(facts, {"judge_agree": 3, "judge_sample": 4, "judge_counted": True})
        self.assertEqual(qw.clean_step("Nothing to delete.", "No old images of the stack: nothing to remove.")[1],
                         {"clean_plan": False})

    def calendar(self, lines):
        folder = self.root / "tasks"
        folder.mkdir(exist_ok=True)
        (folder / "2026-12.md").write_text("---\ntitle: t\n---\n\n# t\n\n" + "\n".join(lines) + "\n")
        return folder

    def test_worklog(self):
        today = date(2026, 12, 18)
        folder = self.calendar(["## 2026-12-17 Thu", "",
                                f"- [ ] notes: {qw.WEEKLY_TASK} `t-aaaa`",
                                f"- [ ] other-repo: {qw.WEEKLY_TASK} `t-bbbb`", ""])
        calls = []
        text, facts = qw.worklog(lambda *a: calls.append(a) or "", folder, today, dry_run=True)
        self.assertEqual(calls, [])                                          # a dry run changes nothing
        self.assertIn("Would run: scrat tasks done t-aaaa", text)
        text, facts = qw.worklog(lambda *a: calls.append(a) or "", folder, today)
        self.assertEqual(calls, [("pull",), ("done", "t-aaaa"),
                                 ("add", qw.WEEKLY_TASK, "--date", "2026-12-25", "--repo", "notes"),
                                 ("add", qw.UPGRADE_TASK, "--date", "2027-01-01", "--repo", "notes")])
        self.assertEqual(facts, {"tasks": 3})
        folder = self.calendar(["## 2026-12-25 Fri", "", f"- [ ] notes: {qw.WEEKLY_TASK} `t-cccc`", "",
                                "## No date", "", f"- [ ] notes: {qw.UPGRADE_TASK} `t-dddd`"])
        calls.clear()
        text, facts = qw.worklog(lambda *a: calls.append(a) or "", folder, today)
        self.assertEqual((calls, facts), ([("pull",)], {"tasks": 0}))      # both tasks in place
        self.assertIn("in place", text)


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(os.path.realpath(self.tmp.name))
        self.root = root
        (root / "map.toml").write_text("[orgs.test]\n")
        (root / "local.toml").write_text(f'work_root = "{root.as_posix()}"\ndevice = "dev1"\n', encoding="utf-8")
        self.saved = {k: os.environ.get(k) for k in ("SCRAT_LOG_DIR", "SCRAT_MAP",
                                                     "SCRAT_LOCAL_MAP")}
        os.environ.update({"SCRAT_LOG_DIR": str(root / "logs"), "SCRAT_MAP": str(root / "map.toml"),
                           "SCRAT_LOCAL_MAP": str(root / "local.toml")})

    def tearDown(self):
        for key, value in self.saved.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)
        self.tmp.cleanup()

    def rows(self):
        return [json.loads(line) for f in (self.root / "quality").rglob("*.jsonl")
                for line in f.read_text().splitlines()]

    def test_run_continues_after_a_failure(self):
        printed = []

        def broken():
            raise ValueError("bad row")

        steps = [("export", lambda: "3 sessions sent."),
                 ("down", lambda: (_ for _ in ()).throw(SystemExit("the memory container is down"))),
                 ("judge", lambda: ("agrees", {"judge_agree": 2, "judge_sample": 2, "judge_counted": False})),
                 ("broken", broken),
                 ("report", lambda: ("Fix first", {"fix_first": 1}))]
        text, failed = qw.run(steps, local={"device": "dev1"}, out=printed.append)
        self.assertEqual(failed, ["down", "broken"])
        self.assertIn("\n## judge\n", printed)                                  # the steps after a failure ran
        self.assertIn("Failed: ValueError: bad row", printed)
        self.assertIn("| down | failed |", text)
        self.assertIn("judge agrees on 2 of 2 (does not count yet)", text)
        self.assertIn("ask an agent to fix the 1 Fix first items", text)
        self.assertIn("fix the failed steps: down, broken", text)
        self.assertIn("in a row with no failed step: 0", text)
        [row] = self.rows()
        self.assertEqual((row["event"], row["failed"], row["fix_first"]), ("weekly", ["down", "broken"], 1))

    def test_judge_off_is_not_a_failure(self):
        from scrat import judge_channel
        printed = []
        steps = [("export", lambda: "ok"), ("judge", lambda: qw.judge_step(judge_channel.OFF_TEXT))]
        text, failed = qw.run(steps, local={"device": "dev1"}, out=printed.append)
        self.assertEqual(failed, [])
        self.assertIn(judge_channel.OFF_TEXT, printed)
        self.assertIn("| judge | off |", text)
        self.assertIn("2 steps, 0 failed", text)
        self.assertNotIn("fix the failed steps", text)
        self.assertIn("in a row with no failed step: 1", text)
        [row] = self.rows()
        self.assertEqual((row["steps"]["judge"], row["failed"]), ("off", []))

    def test_streak_and_dry_run(self):
        ok = [("export", lambda: "ok")]
        start = datetime(2026, 12, 18, 10, tzinfo=timezone.utc)
        for n in range(3):
            text, failed = qw.run(ok, local={"device": "dev1"}, out=lambda _: None, now=start + timedelta(days=n))
        self.assertEqual(failed, [])
        self.assertIn("in a row with no failed step: 3 (the goal is 4)", text)
        text, _ = qw.run(ok, dry_run=True, local={"device": "dev1"}, out=lambda _: None)
        self.assertIn("Dry run: no quality log row.", text)
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(qw.streak([{"time": "1", "failed": []}, {"time": "2", "failed": ["x"]},
                                    {"time": "3", "failed": []}]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
