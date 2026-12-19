"""Design date reminders for the start hook. Standard library only.

The docs-lifecycle rule "Decide the build date of an old design": from the 14th of each month, list the designs
("Designs, not built" of each docs board) that are 1 month old or more by their folder date and have no "Build on"
date after today. Designs that are 3 months old and not planned for the next 3 months are on-hold candidates.
It reads files only: no git, no network. A board that it cannot read is skipped.
"""
import calendar
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import re

FROM_DAY = 14            # the list shows from this day of each month to the month end
DUE_MONTHS = 1
HOLD_MONTHS = 3
LIMIT = 900              # characters of the block
TITLES = 8               # titles of this repo's board at most
TITLE_LIMIT = 60
RULE = 'docs-lifecycle: "Decide the build date of an old design"'
OFFER = ("Offer them to the owner in one line: decide or shift \"Build on\", put on hold, or ignore. "
         "Change nothing without the owner's answer.")
DECEMBER = "December: the yearly check of the on-hold issues is due. Ask the owner before you run gh issue list."
SECTION = re.compile(r"^## Designs, not built[ \t]*\n(.*?)(?=^## |\Z)", re.S | re.M)
LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
FOLDER_DATE = re.compile(r"^(?:\./)?(\d{4})-?(\d{2})-?(\d{2})")     # 202611261040-name/ or 2026-09-21-name.md
ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


@dataclass
class Design:
    title: str
    written: date        # the folder date
    build_on: date | None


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
        designs.append(Design(" ".join(link.group(1).split()), written, build_on))
    return designs


def is_due(design, today):
    return (add_months(design.written, DUE_MONTHS) <= today
            and (design.build_on is None or design.build_on <= today))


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


def title_line(design, today, candidate):
    title = design.title if len(design.title) <= TITLE_LIMIT else design.title[: TITLE_LIMIT - 1].rstrip() + "…"
    notes = []
    if design.build_on:
        when = ", passed" if design.build_on < today else ", today" if design.build_on == today else ""
        notes.append(f"Build on {design.build_on.isoformat()}{when}")
    if candidate:
        notes.append("on-hold candidate")
    return f"  - {design.written.isoformat()} {title}" + (f" ({'; '.join(notes)})" if notes else "")


def counts(designs, today):
    due = [d for d in designs if is_due(d, today)]
    holds = [d for d in designs if is_hold_candidate(d, today)]
    return due, holds


def part(project, cfg, today, work_root=None):
    """(the block text or "", the number of listed designs of all boards). Never raises."""
    try:
        return _part(project, cfg, today, work_root)
    except Exception:  # the start hook must keep its memory and task parts
        return "", 0


def _part(project, cfg, today, work_root):
    if today.day < FROM_DAY:
        return "", 0
    root = Path(work_root or cfg.get("work_root") or Path.home()).expanduser().resolve()
    top = project.top.resolve()
    mine, others, listed, readable = None, [], 0, False
    for name, folder, board in boards(cfg, root):
        if board is None:
            continue
        readable = True
        due, holds = counts(read_designs(board), today)
        listed += len({id(d) for d in due + holds})
        if mine is None and (folder == top or folder.is_relative_to(top)):
            mine = (name, due, holds)
        elif due or holds:
            others.append((name, due, holds))
    december = today.month == 12 and readable         # the yearly on-hold check needs a docs board
    if not listed and not december:
        return "", 0
    mine_listed = bool(mine and (mine[1] or mine[2]))
    head = [f"Designs to decide ({RULE}), today {today.isoformat()}:"]
    titles = []
    if mine_listed:
        name, due, holds = mine
        head.append(f"- This repo ({name}): {len(due)} due, {len(holds)} on-hold candidates. Oldest first:")
        hold_ids = {id(d) for d in holds}
        rest = [d for d in due if id(d) not in hold_ids]
        titles = ([title_line(d, today, True) for d in sorted(holds, key=lambda d: d.written)]
                  + [title_line(d, today, False) for d in sorted(rest, key=lambda d: d.written)])
    foot = []
    if others:
        others.sort(key=lambda item: (-len(item[1]), item[0]))
        parts = [f"{name} {len(due)} due" + (f", {len(holds)} on-hold candidates" if holds else "")
                 for name, due, holds in others]
        foot.append(("Other docs repos: " if mine_listed else "Docs repos: ") + "; ".join(parts) + ".")
    if listed:
        foot.append(OFFER)
    if december:
        foot.append(DECEMBER)
    room = LIMIT - len("\n".join(head + foot)) - len("\n  - … and 999 more") - 1
    shown = []
    for line in titles[:TITLES]:
        if len("\n".join(shown + [line])) + 1 > room:
            break
        shown.append(line)
    if len(shown) < len(titles):
        shown.append(f"  - … and {len(titles) - len(shown)} more")
    text = "\n".join(head + shown + foot)
    return (text if len(text) <= LIMIT else text[: LIMIT - 1].rstrip() + "…"), listed
