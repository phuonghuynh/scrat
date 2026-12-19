"""Tests of the design date reminders (designs.py) and their block in the start hook. Temp folders and a temp
map only: run with `uv run --script hooks/test_designs.py`."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scrat import designs
from scrat import repo_map

BOARD = """# Proposals board

## Live, with open checks

| Proposal | Live since | Review on | Open |
| --- | --- | --- | --- |
| [Live work](./202609010000-live/proposal.md) | 2026-09-02 | 2026-09-09 | x |

## Designs, not built

| Proposal | Status | Build on | Open |
| --- | --- | --- | --- |
| [Old file design](./2026-09-14-old-file.md) | Proposed | | a |
| [Planned soon](./202609140900-planned-soon/proposal.md) | Approved | 2027-01-10 | b |
| [Planned late](./202609140900-planned-late/proposal.md) | Approved | 2027-06-01 | c |
| [Date passed](./202610010000-date-passed/proposal.md) | Approved | 2026-12-01 | d |
| [Build today](./202610020000-build-today/proposal.md) | Approved | 2026-12-15 | e |
| [One month today](./202611150000-one-month/proposal.md) | Proposed | | f |
| [One day short](./202611160000-day-short/proposal.md) | Proposed | | g |
| [No date link](./no-date/proposal.md) | Draft | | h |

## On hold

[issues](https://github.com/x/y/issues?q=label%3Aon-hold)
"""

NO_COLUMN = """## Designs, not built

| Proposal | Status | Summary |
| --- | --- | --- |
| [Notesapp design](202610100000-notesapp/proposal.md) | Proposed | s |
"""


def titles(found):
    return sorted(d.title for d in found)


def git(path, *args):
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


class ParseTest(unittest.TestCase):
    def test_parse_rows_columns_and_dates(self):
        found = designs.parse(BOARD)
        self.assertEqual(len(found), 7)                                 # the Live table and the no-date row stay out
        first = found[0]
        self.assertEqual((first.title, first.written, first.build_on), ("Old file design", date(2026, 9, 14), None))
        self.assertEqual(found[1].build_on, date(2027, 1, 10))
        notesapp = designs.parse(NO_COLUMN)
        self.assertEqual([(d.title, d.written, d.build_on) for d in notesapp],
                         [("Notesapp design", date(2026, 10, 10), None)])
        self.assertEqual(designs.parse("# Board\n\n## Live\n"), [])

    def test_add_months_keeps_the_month_end(self):
        self.assertEqual(designs.add_months(date(2026, 11, 30), 3), date(2027, 2, 28))
        self.assertEqual(designs.add_months(date(2026, 12, 15), 1), date(2027, 1, 15))

    def test_due_and_hold_candidates(self):
        found = designs.parse(BOARD)
        due, holds = designs.counts(found, date(2026, 12, 15))
        self.assertEqual(titles(due), ["Build today", "Date passed", "Old file design", "One month today"])
        self.assertEqual(titles(holds), ["Old file design", "Planned late"])    # 3 months old, not planned
        due, holds = designs.counts(found, date(2026, 12, 13))
        self.assertNotIn("Old file design", titles(holds))


class PartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.write("grp/app/docs/proposals/index.md", BOARD)             # a nested docs repo
        self.write("grp/tool/docs/proposals/index.md", NO_COLUMN)        # docs in the repo itself
        many = "".join(f"| [Design {n:02} with a long title that the hook must cut short at sixty chars]"
                       f"(./2026090{n % 9 + 1}0000-d{n}/proposal.md) | Proposed | | x |\n" for n in range(30))
        self.write("grp/big/docs/proposals/index.md", "## Designs, not built\n\n| Proposal | Status | Build on | Open |\n"
                   "| --- | --- | --- | --- |\n" + many)
        (self.root / "grp/plain").mkdir(parents=True)
        self.cfg = {"work_root": str(self.root),
                    "docs": {"app-docs": "grp/app/docs", "tool": "grp/tool", "big-docs": "grp/big/docs",
                             "missing-docs": "grp/missing/docs", "plain-docs": "grp/plain"}}

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def project(self, rel):
        return repo_map.Project(top=self.root / rel, key=f"local/{rel}", name=rel.rsplit("/", 1)[-1], org="o",
                                calendar=None)

    def test_quiet_before_the_14th(self):
        self.assertEqual(designs.part(self.project("grp/app"), self.cfg, date(2026, 12, 13)), ("", 0))

    def test_this_repo_in_full_and_counts_of_the_others(self):
        text, listed = designs.part(self.project("grp/app"), self.cfg, date(2026, 12, 15))
        self.assertIn("- This repo (app-docs): 4 due, 2 on-hold candidates. Oldest first:", text)
        lines = text.splitlines()
        self.assertEqual(lines[2], "  - 2026-09-14 Old file design (on-hold candidate)")        # candidates first
        self.assertEqual(lines[3], "  - 2026-09-14 Planned late (Build on 2027-06-01; on-hold candidate)")
        self.assertIn("  - 2026-10-01 Date passed (Build on 2026-12-01, passed)", text)
        self.assertNotIn("Planned soon", text)
        self.assertIn("Other docs repos: big-docs 30 due, 30 on-hold candidates; tool 1 due.", text)
        self.assertIn("Offer them to the owner in one line", text)
        self.assertIn("December: the yearly check", text)
        self.assertEqual(listed, 5 + 30 + 1)

    def test_limit_titles_and_no_december_line(self):
        text, listed = designs.part(self.project("grp/big"), self.cfg, date(2027, 1, 20))
        self.assertLessEqual(len(text), designs.LIMIT)
        title_lines = [line for line in text.splitlines() if line.startswith("  - 2026")]
        self.assertLessEqual(len(title_lines), designs.TITLES)
        self.assertTrue(all(len(line) < 120 for line in title_lines))
        self.assertIn("  - … and ", text)
        self.assertNotIn("December", text)

    def test_repo_with_no_board_gets_the_count_line(self):
        text, _ = designs.part(self.project("grp/plain"), self.cfg, date(2026, 12, 20))
        self.assertNotIn("This repo", text)
        self.assertIn("Docs repos: big-docs 30 due", text)

    def test_nothing_due_and_not_december_is_quiet(self):
        cfg = {"work_root": str(self.root), "docs": {"tool": "grp/tool"}}
        self.assertEqual(designs.part(self.project("grp/tool"), cfg, date(2026, 10, 20)), ("", 0))

    def test_no_december_line_with_no_board(self):
        self.assertEqual(designs.part(self.project("grp/app"), {"work_root": str(self.root)}, date(2026, 12, 20)),
                         ("", 0))
        self.assertIn("December", designs.part(self.project("grp/app"), self.cfg, date(2026, 12, 20))[0])

    def test_a_bad_board_never_fails(self):
        (self.root / "grp/app/docs/proposals/index.md").write_bytes(b"\xff\xfe bad")
        text, _ = designs.part(self.project("grp/app"), self.cfg, date(2026, 12, 15))
        self.assertNotIn("This repo", text)
        self.assertEqual(designs.part(self.project("grp/app"), {"docs": 5}, date(2026, 12, 15)), ("", 0))


class StartHookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        repo = self.root / "grp" / "app"
        (repo / "docs" / "proposals").mkdir(parents=True)
        (repo / "docs" / "proposals" / "index.md").write_text(BOARD, encoding="utf-8")
        git(repo, "init", "-q")
        self.repo = repo
        self.map = self.root / "map.toml"
        self.map.write_text(f'work_root = "{self.root.as_posix()}"\n\n[docs]\n"app-docs" = "grp/app/docs"\n', encoding="utf-8")
        self.local = self.root / "local.toml"
        self.local.write_text('device = "test"\n', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_start(self, today, source="startup"):
        env = {**os.environ, "SCRAT_TODAY": today, "SCRAT_LOG_DIR": str(self.root / "logs"),
               "SCRAT_NO_PULL": "1", "SCRAT_NO_SYNC": "1", "SCRAT_STATE_DIR": str(self.root / "state"),
               "SCRAT_HOME": str(self.root / "home"), "SCRAT_MAP": str(self.map), "SCRAT_LOCAL_MAP": str(self.local),
               "CLAUDE_CONFIG_DIR": str(self.root / "claude")}
        out = subprocess.run([sys.executable, "-m", "scrat", "hook", "start"], capture_output=True, text=True,
                             input=json.dumps({"cwd": str(self.repo), "source": source, "session_id": "s"}), env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def test_block_from_the_14th_not_after_a_compaction(self):
        self.assertNotIn("Designs to decide", self.run_start("2026-12-13"))
        out = self.run_start("2026-12-15")
        self.assertIn("Designs to decide", out)
        self.assertIn("- This repo (app-docs): 4 due", out)
        self.assertNotIn("Designs to decide", self.run_start("2026-12-15", source="compact"))
        rows = [json.loads(line) for f in (self.root / "logs").rglob("*.jsonl") for line in f.read_text().splitlines()]
        self.assertEqual([r["due_designs"] for r in rows], [0, 5, 0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
