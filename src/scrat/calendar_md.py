"""The task calendar in Markdown: one file for each org and month, one `##` heading for each day.

Line: `- [ ] HH:MM repo: text `t-xxxx`` (time optional); a done line ends with `done YYYY-MM-DD`.
"""
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import re
import secrets

ID_CHARS = "0123456789abcdefghjkmnpqrstvwxyz"          # base 32 with no i, l, o, u
TASK = re.compile(r"^- \[(?P<mark>[ x])\] (?:(?P<time>\d{2}:\d{2}) )?(?P<repo>[A-Za-z0-9._-]+): "
                  r"(?P<text>.+?) `(?P<id>t-[0-9a-z]{4})`(?: done (?P<done>\d{4}-\d{2}-\d{2}))?$")
DAY = re.compile(r"^## (\d{4}-\d{2}-\d{2}) (Mon|Tue|Wed|Thu|Fri|Sat|Sun)$")
NO_DATE = "## No date"
FILE = re.compile(r"^\d{4}-\d{2}\.md$")
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")          # fixed: no locale


@dataclass
class Task:
    id: str
    done: bool
    day: date | None
    time: str | None
    repo: str
    text: str
    done_on: date | None
    file: Path

    def line(self):
        head = f"- [{'x' if self.done else ' '}] " + (f"{self.time} " if self.time else "")
        tail = f" done {self.done_on.isoformat()}" if self.done and self.done_on else ""
        return f"{head}{self.repo}: {self.text} `{self.id}`{tail}"


def day_heading(day):
    return f"## {day.isoformat()} {WEEKDAYS[day.weekday()]}" if day else NO_DATE


def prelude(org, month):
    return ["---", f"title: {org} tasks {month}", "type: task-calendar", f"permalink: tasks/{org}/{month}", "---",
            "", f"# {org} tasks, {month}", ""]


def render(head, sections):
    """The text of a month file: the prelude, then the day sections in date order and 'No date' last."""
    def order(heading):
        match = DAY.match(heading)
        return (0, match.group(1)) if match else (2, "") if heading == NO_DATE else (1, heading)
    out = list(head)
    while out and not out[-1].strip():
        out.pop()
    for heading in sorted(sections, key=order):
        lines = list(sections[heading])
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        if lines:
            out += ["", heading, "", *lines]
    return "\n".join(out) + "\n"


class MonthFile:
    """A month file as a prelude and sections, so edits keep free text and fix the order."""

    def __init__(self, path, org, month):
        self.path, self.prelude, self.sections = path, [], {}
        if path.exists():
            current = None
            for raw in path.read_text(encoding="utf-8").splitlines():
                if raw.startswith("## "):
                    current = raw.strip()
                    self.sections.setdefault(current, [])
                elif current is None:
                    self.prelude.append(raw)
                else:
                    self.sections[current].append(raw)
        else:
            self.prelude = prelude(org, month)

    def add(self, task):
        self.sections.setdefault(day_heading(task.day), []).append(task.line())

    def replace(self, task_id, new_line):
        for lines in self.sections.values():
            for i, raw in enumerate(lines):
                if f"`{task_id}`" in raw:
                    if new_line is None:
                        del lines[i]
                    else:
                        lines[i] = new_line
                    return True
        return False

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(render(self.prelude, self.sections), encoding="utf-8")


def load(folder):
    """All tasks of an org folder, and the problems that `check` reports."""
    tasks, problems, seen = [], [], {}
    folder = Path(folder)
    for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        if not FILE.match(path.name):
            problems.append(f"{path.name}: the file name is not YYYY-MM.md")
            continue
        month, heading, last_day, in_front, after_no_date = path.stem, None, None, False, False
        for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            where = f"{path.name}:{n}"
            if n == 1 and raw == "---":
                in_front = True
                continue
            if in_front:
                in_front = raw != "---"
                continue
            if raw.startswith("## "):
                match = DAY.match(raw)
                if raw == NO_DATE:
                    heading, after_no_date = None, True
                elif not match:
                    problems.append(f"{where}: a day heading must be '## YYYY-MM-DD Ddd' or '{NO_DATE}'")
                    continue
                else:
                    heading = date.fromisoformat(match.group(1))
                    if raw != day_heading(heading):
                        problems.append(f"{where}: the weekday must be {WEEKDAYS[heading.weekday()]}")
                    if match.group(1)[:7] != month:
                        problems.append(f"{where}: the day is not in the month of the file")
                    if (last_day and heading <= last_day) or after_no_date:
                        problems.append(f"{where}: the days are not in date order, with '{NO_DATE}' last")
                    last_day = heading
                continue
            if not raw.startswith("- ["):
                continue
            match = TASK.match(raw)
            if not match:
                problems.append(f"{where}: the task line does not match the format")
                continue
            done = match.group("mark") == "x"
            if done != bool(match.group("done")):
                problems.append(f"{where}: a done task needs '[x]' and 'done YYYY-MM-DD', an open task neither")
            if match.group("id") in seen:
                problems.append(f"{where}: the ID {match.group('id')} is also in {seen[match.group('id')]}")
            seen[match.group("id")] = where
            tasks.append(Task(match.group("id"), done, heading, match.group("time"), match.group("repo"),
                              match.group("text"), date.fromisoformat(match.group("done")) if match.group("done") else None,
                              path))
    return tasks, problems


def new_id(tasks):
    """A new task ID; `tasks` holds tasks or IDs that are in use."""
    used = {getattr(t, "id", t) for t in tasks}
    while True:
        task_id = "t-" + "".join(secrets.choice(ID_CHARS) for _ in range(4))
        if task_id not in used:
            return task_id


def month_of(day, today):
    return (day or today).strftime("%Y-%m")


def open_view(tasks, repo, today):
    """Open tasks of one repo, as (overdue, today, no date), and counts for the other repos."""
    mine = [t for t in tasks if not t.done and t.repo == repo]
    others = [t for t in tasks if not t.done and t.repo != repo]
    pick = lambda group, test: sorted((t for t in group if test(t)), key=lambda t: (t.day or today, t.time or ""))
    view = (pick(mine, lambda t: t.day and t.day < today), pick(mine, lambda t: t.day == today),
            pick(mine, lambda t: t.day is None))
    counts = (sum(1 for t in others if t.day and t.day < today), sum(1 for t in others if t.day == today))
    return view, counts
