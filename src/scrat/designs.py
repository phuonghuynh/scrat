"""The designs of the docs boards ("Designs, not built" of each board). Standard library only.

A design that is 3 months old by its folder date, and not planned for the next 3 months in its "Build on" cell, needs a
decision of the owner in the monthly review (monthly.py). It reads files only: no git, no network. A board that it
cannot read is skipped.
"""
import calendar
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import re

FROM_DAY = 14            # the monthly review shows from this day of each month to the month end
HOLD_MONTHS = 3
SECTION = re.compile(r"^## Designs, not built[ \t]*\n(.*?)(?=^## |\Z)", re.S | re.M)
LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
FOLDER_DATE = re.compile(r"^(?:\./)?(\d{4})-?(\d{2})-?(\d{2})")     # 202611261040-name/ or 2026-09-21-name.md
ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


@dataclass
class Design:
    title: str
    written: date        # the folder date
    build_on: date | None
    link: str = ""       # the path of the proposal, from the folder of the board


def add_months(day, months):
    years, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + years, month + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def to_date(match):
    try:
        return date(*map(int, match.groups())) if match else None
    except ValueError:
        return None


def cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def parse(text):
    """The designs of a board, in board order. The columns are found by their header names."""
    section = SECTION.search(text)
    if not section:
        return []
    rows = [line for line in section.group(1).splitlines() if line.lstrip().startswith("|")]
    if not rows:
        return []
    header = [name.lower() for name in cells(rows[0])]
    build_col = header.index("build on") if "build on" in header else None
    designs = []
    for row in rows[1:]:
        parts = cells(row)
        link = LINK.search(parts[0]) if parts else None
        written = to_date(FOLDER_DATE.match(link.group(2))) if link else None
        if not written:
            continue                         # the separator line, or a row whose link has no date
        build_on = None
        if build_col is not None and build_col < len(parts):
            build_on = to_date(ISO.search(parts[build_col]))
        designs.append(Design(" ".join(link.group(1).split()), written, build_on,
                              link.group(2)))
    return designs


def is_hold_candidate(design, today):
    planned = design.build_on is not None and today <= design.build_on <= add_months(today, HOLD_MONTHS)
    return add_months(design.written, HOLD_MONTHS) <= today and not planned


def board_path(folder):
    for board in (folder / "proposals" / "index.md", folder / "docs" / "proposals" / "index.md"):
        if board.is_file():
            return board
    return None


def boards(cfg, work_root):
    """(name, docs folder, board path or None) for each entry of the [docs] table."""
    out = []
    for name, rel in cfg.get("docs", {}).items():
        folder = (work_root / rel).resolve()
        out.append((name, folder, board_path(folder)))
    return out


def read_designs(board):
    try:
        return parse(board.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return []
