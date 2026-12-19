"""Board reviews and the worklog, in step (owner request, 2026-12-17; record technical/0012). Standard library only.

The docs board is the source of the reviews (D6 of the task calendar: the board wins). Each row of "Live, with open
checks" with a "Review on" date needs one open task "Board review: <title>" of its source repo, on that date:
- add: a Live row with no open review task;
- move: an open review task whose date is not the "Review on" date of its row;
- close: an open review task whose proposal is not a Live row any more (reviewed, trimmed to a design, or deleted);
- docs: the owner closed the review task (on GitHub) for its Review on date, but the proposal is still Live. The
  close is the owner's approval of the review: an agent does the docs steps, then the row leaves Live. `--apply`
  does not touch these; it never adds a task back for them.
A board that this device cannot read is never judged. `scrat tasks reviews` lists the fixes and `--apply` makes them;
`scrat tasks done` and `move` refuse a review task change that the board does not show yet; the start hook gives one
line for the repo of the session. It reads files only, except `source_of`, which asks git for the repo of a board.
"""
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import re

from . import calendar_md as cal
from . import designs
from . import repo_map

PREFIX = "Board review:"
TITLE_MAX = 100
LIVE = re.compile(r"^## Live, with open checks[ \t]*\n(.*?)(?=^## |\Z)", re.S | re.M)


@dataclass
class Row:
    org: str | None
    repo: str
    title: str
    review_on: date | None
    board: Path


@dataclass
class Fix:
    kind: str                   # add, move, close or docs
    org: str | None
    repo: str
    title: str
    task_id: str | None
    day: date | None


def norm(title):
    """A title as a task can hold it: no backticks (scrat tasks refuses them), one space between words."""
    return " ".join(title.replace("`", "").split())


def short(title):
    title = norm(title)
    return title if len(title) <= TITLE_MAX else title[:TITLE_MAX - 1].rstrip() + "…"


def same(task_title, row_title):
    task, full = norm(task_title), norm(row_title)
    return task in (full, short(full)) or (task.endswith("…") and full.startswith(task[:-1].rstrip()))


def live_rows(text):
    """[(title, Review on date or None)] of the "Live, with open checks" table."""
    section = LIVE.search(text)
    lines = [l for l in section.group(1).splitlines() if l.lstrip().startswith("|")] if section else []
    if not lines:
        return []
    header = [name.lower() for name in designs.cells(lines[0])]
    col = header.index("review on") if "review on" in header else None
    out = []
    for line in lines[1:]:
        parts = designs.cells(line)
        link = designs.LINK.search(parts[0]) if parts else None
        if not link:
            continue
        day = designs.to_date(designs.ISO.search(parts[col])) if col is not None and col < len(parts) else None
        out.append((" ".join(link.group(1).split()), day))
    return out


def source_of(folder, cfg):
    """(org, repo short name) of the source repo of a docs folder: the repo itself, or the repo around docs/."""
    top = folder.parent if folder.name == "docs" and (folder.parent / ".git").exists() else folder
    project = repo_map.find_project(top, cfg, {})
    return (project.org, project.name) if project else (None, folder.name)


def board_rows(board, org, repo):
    try:
        return [Row(org, repo, title, day, board) for title, day in live_rows(board.read_text(encoding="utf-8"))]
    except (OSError, UnicodeDecodeError):
        return []


def all_rows(cfg):
    """(rows of every readable board, the repos whose board was read)."""
    work = Path(cfg.get("work_root", Path.home())).expanduser()
    rows, read = [], set()
    for _, folder, board in designs.boards(cfg, work):
        if board is None:
            continue
        org, repo = source_of(folder, cfg)
        read.add(repo)
        rows += board_rows(board, org, repo)
    return rows, read


def review_tasks(calendars, done=False):
    """[(org, task)] of the open (or, with done, the closed) review tasks of each calendar folder."""
    return [(org, t) for org, folder in calendars.items() for t in cal.load(folder)[0]
            if t.done == done and t.text.startswith(PREFIX)]


def title_of(task):
    return task.text[len(PREFIX):].strip()


def compare(rows, tasks, read, closed=()):
    """The fixes that make the open review tasks match the Live rows of the boards in `read`. `closed`: the closed
    review tasks; one closed for the row's Review on date means that the docs review is due, not a new task."""
    fixes, matched = [], set()
    for row in rows:
        if row.review_on is None:
            continue
        found = [(org, t) for org, t in tasks if t.repo == row.repo and same(title_of(t), row.title)]
        if not found:
            done = next(((o, t) for o, t in closed if t.repo == row.repo and t.day == row.review_on
                         and same(title_of(t), row.title)), None)
            if done:
                fixes.append(Fix("docs", done[0], row.repo, short(row.title), done[1].id, row.review_on))
            else:
                fixes.append(Fix("add", row.org, row.repo, short(row.title), None, row.review_on))
            continue
        matched.update(t.id for _, t in found)
        org, task = found[0]
        if task.day != row.review_on:
            fixes.append(Fix("move", org, row.repo, title_of(task), task.id, row.review_on))
    for org, task in tasks:
        if task.id not in matched and task.repo in read:
            fixes.append(Fix("close", org, task.repo, title_of(task), task.id, None))
    return fixes


def blocking_row(cfg, repo, title):
    """The Live row of a review task, or None when the board shows no Live row for it (or cannot be read)."""
    rows, _ = all_rows(cfg)
    return next((r for r in rows if r.repo == repo and same(title, r.title)), None)


def start_line(project, cfg, checkouts, cli="scrat tasks"):
    """One start hook line when the board of this repo and its review tasks differ; '' otherwise. No git.
    cli: the tasks command that the line names (the start hook gives the form with --home)."""
    if not project.calendar or project.org in (None, "skip"):
        return ""
    rows = [r for _, root in checkouts for board in [designs.board_path(root)] if board
            for r in board_rows(board, project.org, project.name)]
    if not rows and not checkouts:
        return ""
    calendars = {project.org: project.calendar}
    tasks = [(o, t) for o, t in review_tasks(calendars) if t.repo == project.name]
    closed = [(o, t) for o, t in review_tasks(calendars, done=True) if t.repo == project.name]
    fixes = compare(rows, tasks, {project.name}, closed)
    if not fixes:
        return ""
    lines = []
    docs = [f for f in fixes if f.kind == "docs"]
    if docs:
        names = "; ".join(f.title[:60] for f in docs[:3]) + (" …" if len(docs) > 3 else "")
        lines.append(f"The owner closed {len(docs)} review tasks of {project.name} whose proposals are still Live "
                     f"({names}), label docs-review-due. The close approves the review: run {cli} reviews to read "
                     "the comments of each issue, do the action that they ask for (review and delete or trim the "
                     f"proposal, postpone, hold or drop), then {cli} reviews --apply. Commits still need the owner.")
    count = {k: sum(f.kind == k for f in fixes) for k in ("add", "move", "close")}
    parts = ", ".join(f"{n} to {k}" for k, n in count.items() if n)
    if parts:
        lines.append(f"Board reviews of {project.name} differ from the worklog ({parts}). The board wins: run "
                     f"{cli} reviews, then reviews --apply.")
    return "\n".join(lines)


def docs_due(cfg, calendars, skip=()):
    """[Fix of kind docs] of every readable board: the owner closed the review task, the proposal is still Live. The
    org of a fix is the org of its closed task. Files only, no git: the repo of a board is its [docs] key without
    "-docs". skip: docs folders to leave out."""
    work = Path(cfg.get("work_root", Path.home())).expanduser()
    open_tasks, closed = review_tasks(calendars), review_tasks(calendars, done=True)
    out = []
    for name, folder, board in designs.boards(cfg, work):
        if board is None or folder in skip:
            continue
        repo = name.removesuffix("-docs")
        tasks = [(o, t) for o, t in open_tasks if t.repo == repo]
        done = [(o, t) for o, t in closed if t.repo == repo]
        out += [f for f in compare(board_rows(board, None, repo), tasks, {repo}, done) if f.kind == "docs"]
    return out


def other_line(project, cfg, own_checkouts):
    """One start hook line for every session: the docs reviews due in the other repos (the owner closed the review
    task, the proposal is still Live). Files only, no git."""
    calendars = {org: repo_map.ROOT / spec["calendar"] for org, spec in cfg.get("orgs", {}).items()
                 if spec.get("calendar")}
    due = {}
    for fix in docs_due(cfg, calendars, {root for _, root in own_checkouts}):
        due[fix.repo] = due.get(fix.repo, 0) + 1
    if not due:
        return ""
    names = ", ".join(f"{repo} {n}" for repo, n in sorted(due.items()))
    return (f"Docs reviews due in other repos (the owner closed their review tasks, the proposals are still Live; "
            f"label docs-review-due): {names}. Do them in a session in that repo.")


def docs_plan(due, labeled, read):
    """(task IDs to label, task IDs to unlabel). due: {task ID: Fix of kind docs}; labeled: {task ID: (number,
    repo)}. A label leaves only when the repo's board was read on this device and the task is no longer due."""
    add = sorted(tid for tid in due if tid not in labeled)
    remove = sorted(tid for tid, (_, repo) in labeled.items() if tid not in due and repo in read)
    return add, remove

