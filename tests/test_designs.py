"""Tests of the designs of the docs boards (designs.py)."""
from datetime import date
import unittest

from scrat import designs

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

    def test_hold_candidates(self):
        found = designs.parse(BOARD)
        holds = lambda day: titles(d for d in found if designs.is_hold_candidate(d, day))
        self.assertEqual(holds(date(2026, 12, 14)), ["Old file design", "Planned late"])    # 3 months old, not planned
        self.assertEqual(holds(date(2026, 12, 13)), [])                 # one day short of 3 months
        self.assertEqual(found[0].link, "./2026-09-14-old-file.md")


if __name__ == "__main__":
    unittest.main(verbosity=2)
