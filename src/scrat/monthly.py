"""The monthly design review: a part of `scrat tasks daily` from the 14th of each month to the month end (owner
request, 2026-12-23; proposal 202612230946-worklog-monthly-design-review). Standard library only.

- Designs to decide: the designs of the docs boards of the org that are 3 months old or more and not planned for the
  next 3 months (designs.is_hold_candidate). The owner decides: a build date, on hold, or ignore.
- On hold, expired: the open issues with the label on-hold, 3 months after the design went on hold. The owner decides:
  extend (3 more months from today) or remove (the label leaves and the issue closes; git keeps the files).
Nothing changes without the owner's answer: this module only reads, and monthly_actions.py does the picks. The pull
writes the open on-hold issues of each org to a state file, so the start hook reads files only.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
from pathlib import Path
import re
from urllib.parse import quote

from . import designs
from . import repo_map
from . import todos

NAME = "on-hold.json"
LABEL = "on-hold"
ABOUT = 90
YEARLY_MONTH = 1            # the yearly check of every on-hold design: January (owner, 2026-12-23)
WORKERS = 6
SINCE = re.compile(r"On hold since (\d{4})-(\d{2})-(\d{2})")
KEEP = re.compile(r"^\[scrat\] Keep until (\d{4})-(\d{2})-(\d{2})")
YEAR = re.compile(r"^\[\d{4}\]\s*")
PROPOSAL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/(?:tree|blob)/([0-9a-f]{7,40})/[^\s)>\]]*")
RESTORE = re.compile(r"git checkout ([0-9a-f]{7,40})\b")        # an issue with no link to the pushed commit
HEADING = re.compile(r"^#+\s")
GOAL = re.compile(r"^##+ (?:[\d.]+ )?(?:Goal|Summary|Problem|Context)\b", re.I)
NOT_PROSE = re.compile(r"^(?:#|\||```|<|!\[|-{3,}|\**(?:status|shipped|date|owner|on hold|related|files|family|before|terms|read this issue|"
                       r"written|\d{4}-\d{2}-\d{2})\b)", re.I)


def org_of(cfg, rel):
    """The org of a docs checkout from its path under work_root: [repos], then [groups]. Files only, no git."""
    parts = Path(rel).parts
    for size in range(len(parts), 0, -1):
        org = cfg.get("repos", {}).get("/".join(parts[:size]))
        if org:
            return org
    return cfg.get("groups", {}).get(parts[0]) if parts else None


def docs_of(cfg, org):
    """{docs repo name: path under work_root} of an org."""
    return {name: rel for name, rel in cfg.get("docs", {}).items() if org_of(cfg, rel) == org}


def clip(text, limit=ABOUT):
    text = " ".join(designs.LINK.sub(lambda m: m.group(1), text).replace("|", "/").replace("*", "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def about(text):
    """The first prose of the Goal (or Summary, Problem, Context) section, else of the whole text. "" with none."""
    lines = text.splitlines()
    start = next((n + 1 for n, line in enumerate(lines) if GOAL.match(line)), None)
    for block in ([lines[start:]] if start is not None else []) + [lines]:
        words, skipping, fenced = [], False, False
        for line in block:
            line = re.sub(r"^(?:[-*>]|\d+\.)\s+", "", line.strip())
            if line.startswith("```"):
                fenced = not fenced
                continue
            if fenced:
                continue
            if not line:
                if words:
                    break
                skipping = False
                continue
            if HEADING.match(line):
                if words or (start is not None and block is not lines):
                    break
                continue
            if not words and (skipping or NOT_PROSE.match(line)):
                skipping = True             # a status, table or image paragraph: skip it to its end
                continue
            words.append(line)
        if words:
            return clip(" ".join(words))
    return ""


def day_of(match):
    return designs.to_date(match) if match else None


def parse_hold(issue, repo, org, people):
    """The state of one on-hold issue. until: 3 months after the hold date, or the date of the last trusted keep
    comment. An issue with no hold date in its body counts from its creation."""
    body = issue.get("body") or ""
    created = day_of(designs.ISO.search(str(issue.get("createdAt") or "")[:10]))
    since = day_of(SINCE.search(body)) or created
    if since is None:
        return None
    keeps = [day_of(KEEP.match(c.get("body") or "")) for c in issue.get("comments") or []
             if (c.get("author") or {}).get("login") in people]
    until = next((day for day in reversed(keeps) if day), designs.add_months(since, designs.HOLD_MONTHS))
    link, restore = PROPOSAL.search(body), RESTORE.search(body)
    ref = f"[{link.group(1)[:7]}]({link.group(0)})" if link else restore.group(1)[:7] if restore else ""
    return {"org": org, "repo": repo, "number": issue["number"], "title": YEAR.sub("", issue.get("title") or ""),
            "about": about(body), "since": since.isoformat(), "until": until.isoformat(),
            "ref": ref, "url": issue.get("url") or ""}


def refresh(cfg, org, owner, people, gh):
    """Read the open on-hold issues of each docs repo of the org, and save them. Returns the notes of the repos that
    failed: they keep their last items. The items of the other orgs stay."""
    names = sorted(docs_of(cfg, org))
    if not names:
        return []

    def read(name):
        out = gh(["issue", "list", "-R", repo_map.docs_repo(cfg, name, owner), "--label", LABEL, "--state", "open",
                  "--limit", "300", "--json", "number,title,body,createdAt,comments,url"])
        return [hold for hold in (parse_hold(i, name, org, people) for i in json.loads(out or "[]")) if hold]

    fresh, notes, failed = [], [], set()
    with ThreadPoolExecutor(WORKERS) as pool:
        for name, job in [(name, pool.submit(read, name)) for name in names]:
            try:
                fresh += job.result()
            except Exception as error:      # one repo never stops the others
                failed.add(name)
                notes.append(f"on-hold issues of {name}: {type(error).__name__}: {error}; the last state is used.")
    kept = [i for i in todos.load(NAME) if i.get("org") != org or i.get("repo") in failed]
    todos.save(kept + fresh, NAME)
    return notes


def to_decide(cfg, org, today):
    """[(docs repo, board, Design)] of the org, oldest first; [] before the 14th. Files only."""
    if today.day < designs.FROM_DAY:
        return []
    work = Path(cfg.get("work_root") or Path.home()).expanduser().resolve()
    mine, out = docs_of(cfg, org), []
    for name, _, board in designs.boards(cfg, work):
        if board is not None and name in mine:
            out += [(name, board, d) for d in designs.read_designs(board) if designs.is_hold_candidate(d, today)]
    return sorted(out, key=lambda row: (row[2].written, row[0]))


def holds(org):
    return [i for i in todos.load(NAME) if i.get("org") == org]


def expired(org, today):
    """The on-hold designs of the org whose 3 months ended, oldest first; [] before the 14th."""
    if today.day < designs.FROM_DAY:
        return []
    return sorted((i for i in holds(org) if date.fromisoformat(i["until"]) <= today),
                  key=lambda i: (i["since"], i["repo"], i["number"]))


def phrase(cfg, org, today):
    """The counts for the daily ask, or "" with nothing to decide."""
    decide, ended = len(to_decide(cfg, org, today)), len(expired(org, today))
    return f"{decide} designs to decide, {ended} expired on-hold designs" if decide + ended else ""


def proposal_about(board, design):
    try:
        return about((board.parent / design.link).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return ""


def link_to(board, design):
    """The title as a link to the file of the proposal on this device."""
    path = (board.parent / design.link.split("#")[0]).resolve()
    return f"[{clip(design.title)}]({quote(path.as_posix(), safe='/:')})"


def issue_link(item):
    text = f"{item['repo'].removesuffix('-docs')}#{item['number']}"
    return f"[{text}]({item['url']})" if item.get("url") else text


def tables(cfg, org, today):
    """The Markdown lines of the monthly review for `scrat tasks daily`; [] before the 14th or with nothing to say."""
    if today.day < designs.FROM_DAY:
        return []
    decide, ended, lines = to_decide(cfg, org, today), expired(org, today), []
    if decide:
        lines += ["", "## Designs to decide (3 months old or more)", "",
                  "| # | Repo | Design | About | Written | Build on |", "| --- | --- | --- | --- | --- | --- |"]
        lines += [f"| D{n} | {name.removesuffix('-docs')} | {link_to(board, d)} | {proposal_about(board, d)} | "
                  f"{d.written.isoformat()} | {d.build_on.isoformat() if d.build_on else ''} |"
                  for n, (name, board, d) in enumerate(decide, 1)]
        lines += ["", "Choices: build on DATE (the Build on cell of the board), hold (T daily --hold REPO/PROPOSAL ..., the "
                  "folder name of the proposal), or ignore."]
    if ended:
        lines += ["", "## On hold, expired: extend or remove", "",
                  "| # | Repo | Design | About | On hold since | Git ref |", "| --- | --- | --- | --- | --- | --- |"]
        lines += [f"| H{n} | {issue_link(i)} | {clip(i['title'])} | {i['about']} | "
                  f"{i['since']} | {i['ref']} |" for n, i in enumerate(ended, 1)]
        until = designs.add_months(today, designs.HOLD_MONTHS).isoformat()
        lines += ["", f"Choices: extend to {until} (T daily --extend REPO#N ...), or remove (T daily --remove "
                  "REPO#N ...: the issue closes and the label leaves; git keeps the files)."]
    if today.month == YEARLY_MONTH and holds(org):
        counts = {}
        for item in holds(org):
            counts[item["repo"]] = counts.get(item["repo"], 0) + 1
        lines += ["", f"January: the yearly check of all {sum(counts.values())} on-hold designs: "
                  + ", ".join(f"{repo} {n}" for repo, n in sorted(counts.items()))
                  + f". List them with gh issue list -R OWNER/REPO --label {LABEL} after the owner agrees."]
    if decide or ended:
        lines += ["", "Read each proposal, write its About as one short, clear sentence, show the owner the tables, and ask once for all "
                  "rows. Change nothing without the owner's answer. Each T daily option prints a plan; --apply does it."]
    return lines
