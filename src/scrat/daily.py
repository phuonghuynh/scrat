"""The daily review of an org: one ask a day at session start, and the list of `scrat tasks daily` (owner request,
2026-12-19; proposal 202612191124-review-todo). Standard library only.

- The start hook asks once a day for each org and each device: when the org has due work (overdue tasks, tasks of
  today, agent to-dos, docs reviews due) and the state file has no answer of today. The agent asks the owner in its
  first reply. `scrat tasks daily` writes `run`, `scrat tasks daily --skip` writes `skip`; with no answer, the next session
  of the day asks again. No ask after a compaction.
- The default answer (owner request, 2026-12-22): dispatch the review to a new session with the first prompt
  `/scrat-worklog ORG`, so the owner goes on with the current request. The new session runs `scrat tasks daily`, which
  writes `run`. A session whose first prompt is `/scrat-worklog` does not ask.
- `scrat tasks daily` prints one numbered table of the due work of every repo of the org. The skill scrat-worklog
  (agents/claude/skills/) runs it, does the items that the owner picks and closes each finished item.
- The start hook part reads files only: the worklog read copy, the agent-todo state file and the docs boards.
- The review step of the skill (owner request, 2026-12-21; proposal 202612212039-worklog-review-step) checks each
  task, board review and agent to-do row, and ends it with `T note REF "what it found" [--close]`.
- From the 14th of each month, the ask and the table also hold the monthly design review (monthly.py).
"""
from dataclasses import dataclass
from datetime import date
import json
import os
from pathlib import Path
import time

from . import calendar_md as cal
from . import monthly
from . import repo_map
from . import reviews
from . import todos
from . import worklog

TITLE = 90
COMMENT_TITLE = 160         # a closed issue row holds its title and the last comment of the owner
STATE_NAME = "daily-review.json"
DISPATCH = "Dispatch to a new session"     # the default answer of the daily ask (owner request, 2026-12-22)
REVIEW_CLOSE = "scrat-docs review, then T reviews --apply"
FOUND = '"what it found"'


def note_close(ref, close=True):
    """The `note` command that ends the review of a row: --close is for a review that passed."""
    return f"T note {ref}{' [--close]' if close else ''} {FOUND}"


@dataclass
class Item:
    when: str           # "overdue YYYY-MM-DD", "today", "closed YYYY-MM-DD" (a docs review), "no date" or ""
    kind: str           # task, board review, docs review or agent to-do
    repo: str
    text: str
    ref: str            # the task ID, or "#N" for an agent-todo issue
    close: str          # how to close it; T is the scrat tasks command of the table head
    todo: int | None = None   # the agent-todo issue of the same task: one row, not two
    comment: int | None = None    # a closed issue with new comments of the owner: its number


def state_file():
    return worklog.state_dir() / STATE_NAME


def load_state():
    try:
        data = json.loads(state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def answered(org, today):
    """True when this device has an answer (run or skip) of the org for today."""
    entry = load_state().get(org)
    return isinstance(entry, dict) and entry.get("day") == today.isoformat()


def mark(org, today, how):
    """Write the answer of the org for today: run or skip."""
    state = load_state()
    state[org] = {"day": today.isoformat(), "how": how, "time": round(time.time())}
    path = state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def calendars_of(cfg):
    return {org: repo_map.ROOT / spec["calendar"] for org, spec in cfg.get("orgs", {}).items() if spec.get("calendar")}


def uses_worklog(cfg, org):
    return bool(cfg.get("orgs", {}).get(org, {}).get("worklog"))


def org_todos(items, tasks, worklog_org=True):
    """The agent-todo issues of an org: its calendar has the issue's task ID, or else the issue's repo. An issue with
    neither shows in each worklog org."""
    ids, repos = {t.id for t in tasks}, {t.repo for t in tasks}
    out = []
    for item in items:
        task, repo = item.get("task"), item.get("repo")
        if task in ids or (task not in ids and repo in repos) or (worklog_org and not task and not repo):
            out.append(item)
    return out


def clean(text, limit=TITLE):
    text = " ".join(str(text).replace("|", "/").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def collect(tasks, today, todo_items, docs, closed_items=()):
    """[Item] in the order of work: overdue (oldest first), today, docs reviews, closed issues with new comments of
    the owner, agent to-dos, no date. An agent-todo issue or a commented closed issue of a listed task joins the row
    of that task; a closed issue that is also an agent to-do is one agent to-do row."""
    def task_item(task, when):
        review = task.text.startswith(reviews.PREFIX)
        return Item(when, "board review" if review else "task", task.repo, task.text, task.id,
                    REVIEW_CLOSE if review else note_close(task.id))

    open_tasks = [t for t in tasks if not t.done]
    order = lambda t: (t.day or today, t.time or "", t.repo, t.id)
    overdue = sorted((t for t in open_tasks if t.day and t.day < today), key=order)
    due = sorted((t for t in open_tasks if t.day == today), key=order)
    no_date = sorted((t for t in open_tasks if t.day is None), key=order)
    out = [task_item(t, f"overdue {t.day.isoformat()}") for t in overdue]
    out += [task_item(t, "today") for t in due]
    out += [Item(f"closed {f.day.isoformat()}" if f.day else "", "docs review", f.repo, f"Board review: {f.title}",
                 f.task_id or "", REVIEW_CLOSE) for f in docs]
    out += [task_item(t, "no date") for t in no_date]
    by_task = {i.ref: i for i in out if i.ref}
    rest = []
    for todo in todo_items:
        number, row = todo["number"], by_task.get(todo.get("task"))
        if row:                 # a task row: its note removes the label too; a review row: a note with no close
            row.todo = number
            if row.kind != "task":
                row.close = f"{row.close}; {note_close(number, close=False)}"
        else:
            rest.append(Item("", "agent to-do", todo.get("repo") or "no repo", todo.get("title") or "", f"#{number}",
                             note_close(number), number))
    commented = []
    numbers = {todo["number"] for todo in todo_items}
    for issue in closed_items:
        number, row = issue["number"], by_task.get(issue.get("task"))
        if number in numbers:
            continue
        done = f'T todos --done {number} "what was done"'
        if row:                 # a docs review: the board change posts the Done comment
            row.comment = number
            if row.kind != "docs review":
                row.close = f"{row.close}; {done}"
            continue
        last = (issue.get("comments") or [["", "", ""]])[-1][2]
        commented.append(Item(f"closed {issue.get('closed') or ''}".strip(), "closed, comment",
                              issue.get("repo") or "no repo", f"{issue.get('title') or ''} — owner: {last}",
                              f"#{number}", done, comment=number))
    at = next((n for n, i in enumerate(out) if i.when == "no date"), len(out))
    return out[:at] + commented + rest + out[at:]


def counts(items):
    """{overdue, today, docs, comments, todos, no date}: the counts of the items."""
    return {"overdue": sum(i.when.startswith("overdue") for i in items), "today": sum(i.when == "today" for i in items),
            "docs": sum(i.kind == "docs review" for i in items), "comments": sum(i.comment is not None for i in items),
            "todos": sum(i.todo is not None for i in items), "no date": sum(i.when == "no date" for i in items)}


def phrase(n):
    return (f"{n['overdue']} overdue, {n['today']} today, {n['docs']} docs reviews due, {n['comments']} closed issues "
            f"with new comments, {n['todos']} agent to-dos")


def summary(items):
    n = counts(items)
    return f"{len(items)} items in {len({i.repo for i in items})} repos: {phrase(n)}, {n['no date']} with no date."


def org_items(cfg, org, calendar, today, todo_items=None, closed_items=None):
    """(items, calendar problems) of an org, from files: the read copy, the two state files of todos.py, the boards."""
    tasks, problems = cal.load(calendar)
    docs = [f for f in reviews.docs_due(cfg, calendars_of(cfg)) if f.org == org]
    todo_items = todos.load() if todo_items is None else todo_items
    closed_items = todos.load_closed() if closed_items is None else closed_items
    worklog_org = uses_worklog(cfg, org)
    return collect(tasks, today, org_todos(todo_items, tasks, worklog_org), docs,
                   org_todos(closed_items, tasks, worklog_org)), problems


def dispatch_prompt(org):
    """The first prompt of the session that the answer "Dispatch to a new session" starts."""
    return f"/scrat-worklog {org}"


def start_lines(project, cfg, today, source, cli):
    """The daily ask for the start hook: one block, or [] (answered today, nothing due, a compaction). Files only."""
    org = project.org
    if source == "compact" or not project.calendar or org in (None, "skip") or answered(org, today):
        return []
    items, _ = org_items(cfg, org, project.calendar, today)
    n = counts(items)
    plans = monthly.phrase(cfg, org, today)
    if not n["overdue"] + n["today"] + n["docs"] + n["comments"] + n["todos"] and not plans:
        return []
    repos = len({i.repo for i in items if i.when != "no date"})
    prompt = dispatch_prompt(org)
    return [f"Daily review of the org {org} (asked once a day on this device; no answer yet today): {phrase(n)}, in "
            f"{repos} repos{'; monthly design review: ' + plans if plans else ''}. In your first reply, ask the "
            "owner once with AskUserQuestion, then go on with the request. When the owner's first prompt is /scrat-worklog, do not ask: run it. The options, in this order:",
            f'- "{DISPATCH} (Recommended)": start a new session with the prompt {prompt}, then go on with the '
            "request here. Use a tool that starts or suggests a session (such as suggestSession, title "
            f'"Worklog review: {org}"). With no such tool, give the owner this line for a new terminal in this '
            f"folder: claude \"{prompt}\". Change nothing else: the new session answers the ask.",
            '- "Run /scrat-worklog now": invoke the skill scrat-worklog.',
            '- "Ask in the next session": change nothing.',
            f'- "Skip today": run {cli} --org {org} daily --skip.',
            "The owner can type /scrat-worklog at any time."]


def checkout_of(cfg, org, repo):
    """The source checkout of a repo of an org on this device ([repos], then [groups] of the local map), or None."""
    work = Path(cfg.get("work_root", Path.home())).expanduser()
    for rel, value in cfg.get("repos", {}).items():
        if value == org and Path(rel).name == repo and (work / rel).is_dir():
            return work / rel
    for group, value in cfg.get("groups", {}).items():
        if value == org and (work / group / repo / ".git").exists():
            return work / group / repo
    return None


def table(cfg, org, today, items, sync, problems, notes, cli):
    """The Markdown text of `scrat tasks daily`."""
    lines = [f"# Daily review: org {org}, {today.isoformat()}", "", summary(items),
             f"T = {cli} --org {org}"]
    lines += [f"Note: {n}" for n in notes]
    if problems:
        lines.append(f"The calendar has {len(problems)} format problems: run T check.")
    if sync:
        parts = ", ".join(f"{n} to {k}" for k in ("add", "move", "close")
                          for n in [sum(f.kind == k for f in sync)] if n)
        lines.append(f"The boards and the review tasks differ ({parts}). The board wins: run T reviews --apply "
                     "first, then T daily again.")
    plans = monthly.tables(cfg, org, today)
    if not items:
        lines.append("No task is due." if plans else "Nothing is due. The work of today is done.")
        return "\n".join(lines + plans)
    lines += ["", "| # | When | Kind | Repo | Item | Close with |", "| --- | --- | --- | --- | --- | --- |"]
    for n, item in enumerate(items, 1):
        ref = f" `{item.ref}`" if item.ref and not item.ref.startswith("#") else ""
        limit = COMMENT_TITLE if item.kind == "closed, comment" else TITLE
        text = f"{item.ref} {clean(item.text, limit)}" if item.ref.startswith("#") else clean(item.text) + ref
        kind = item.kind
        if item.todo is not None and item.kind != "agent to-do":
            kind += f", agent-todo #{item.todo}"
        if item.comment is not None and item.kind != "closed, comment":
            kind += f", comments #{item.comment}"
        lines.append(f"| {n} | {item.when} | {kind} | {item.repo} | {text} | {item.close} |")
    places = []
    for repo in sorted({i.repo for i in items}):
        path = checkout_of(cfg, org, repo)
        places.append(f"{repo} {path}" if path else f"{repo} (no checkout on this device)")
    repo = cfg.get("worklog", {}).get("repo")
    issue = (f"gh issue list -R {repo} --state all --search TASK-ID, then gh issue view N -R {repo} --comments"
             if repo and uses_worklog(cfg, org) else "the calendar line")
    lines += ["", "Review step: check each task, board review and agent to-do row with read-only checks. Passed and "
              'safe to close: T note REF --close "the evidence"; else T note REF "what it found" (the label agent-todo '
              "leaves). A board review closes only with T reviews --apply.",
              "Checkouts: " + "; ".join(places) + ".",
              f"Details: a task with {issue}; an agent to-do or a closed issue with comments with T todos --repo "
              "REPO; a docs review with T reviews."]
    return "\n".join(lines + plans)
