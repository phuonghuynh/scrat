"""`scrat tasks gaps`: the days on which a repo has commits but no task entry (owner request, 2026-12-17). Read only.

For each org with a calendar (the worklog read copy, or Markdown in tasks.local/), it finds the checkouts of the org
under work_root: the folders of its [groups] and its [repos] exceptions. A docs checkout of the [docs] table inside a
repo counts for that repo. It counts the commits of each day on all branches by the owner's author emails (the
`authors` list of the [worklog] table, else the global `git config user.email`; no merges, no `[bot]` names), and
compares them with the tasks of that repo whose day or "Done on" date is that day. Other people's and CI commits
are not the owner's work, so they never count.
"""
from collections import defaultdict
from datetime import date
import os
from pathlib import Path
import subprocess

from . import calendar_md as cal
from . import repo_map

SUBJECTS = 2


def git(path, *args):
    out = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, timeout=60)
    return out.stdout if out.returncode == 0 else ""


def checkouts(cfg, orgs):
    """{(org, repo short name): [checkout paths]} of the given orgs."""
    work = Path(cfg.get("work_root", Path.home())).expanduser()
    tops = []
    for group, org in cfg.get("groups", {}).items():
        if org in orgs and (work / group).is_dir():
            tops += [p for p in sorted((work / group).iterdir()) if (p / ".git").exists()]
    tops += [work / rel for rel, org in cfg.get("repos", {}).items() if org in orgs and (work / rel / ".git").exists()]
    docs = [Path(os.path.realpath(work / rel)) for rel in cfg.get("docs", {}).values()]
    out = {}
    for top in dict.fromkeys(Path(os.path.realpath(t)) for t in tops):
        project = repo_map.find_project(top, cfg, {})
        if project is None or project.org not in orgs:
            continue
        paths = out.setdefault((project.org, project.name), [])
        paths += [p for p in [top] + [d for d in docs if d != top and d.is_relative_to(top) and (d / ".git").exists()]
                  if p not in paths]
    return out


def owner_emails(cfg):
    listed = cfg.get("worklog", {}).get("authors") or []
    if not listed:
        out = subprocess.run(["git", "config", "--global", "user.email"], capture_output=True, text=True)
        listed = [out.stdout.strip()] if out.stdout.strip() else []
    return {e.lower() for e in listed}


def commits(paths, since, until, authors):
    """{day: [subjects]} of the owner's commits in these checkouts, each commit once."""
    seen, out = set(), defaultdict(list)
    for path in paths:
        # No --since: git stops its walk at the first commit older than the limit, and a rebase or a wrong clock
        # can put an old date on top. The dates are filtered here instead.
        log = git(path, "log", "--all", "--no-merges", "--max-count=20000", "--date=short",
                  "--format=%H%x09%cd%x09%an%x09%ae%x09%s")
        for line in log.splitlines():
            parts = line.split("\t", 4)
            if len(parts) < 5 or parts[0] in seen or "[bot]" in parts[2] or parts[3].lower() not in authors:
                continue
            seen.add(parts[0])
            day = date.fromisoformat(parts[1])
            if since <= day <= until:
                out[day].append(parts[4])
    return out


def entries(calendars):
    """{(repo, day): number of tasks} from the calendar folders: a task counts on its day and on its Done on date."""
    out = defaultdict(int)
    for folder in calendars.values():
        for task in cal.load(folder)[0]:
            for day in {task.day, task.done_on} - {None}:
                out[(task.repo, day)] += 1
    return out


def report(cfg, calendars, since, until, authors=None):
    """Markdown: the repo-days with commits and no task first, then a count of the covered ones."""
    found, authors = entries(calendars), {a.lower() for a in authors} if authors else owner_emails(cfg)
    if not authors:
        return "No owner email: set `authors` in the [worklog] table, or `git config --global user.email`."
    gaps, covered = [], 0
    for (org, repo), paths in sorted(checkouts(cfg, set(calendars)).items()):
        for day, subjects in sorted(commits(paths, since, until, authors).items()):
            if found.get((repo, day)):
                covered += 1
                continue
            first = "; ".join(s[:70] for s in subjects[:SUBJECTS]) + (" …" if len(subjects) > SUBJECTS else "")
            gaps.append(f"| {day.isoformat()} | {org} | {repo} | {len(subjects)} | {first.replace('|', '/')} |")
    lines = [f"# Worklog gaps, {since.isoformat()} to {until.isoformat()}", "",
             f"{len(gaps) + covered} repo-days with commits by {', '.join(sorted(authors))}: {covered} with a task "
             f"entry, {len(gaps)} with none.", ""]
    if gaps:
        lines += ["| Day | Org | Repo | Commits | First commits |", "| --- | --- | --- | ---: | --- |"]
        lines += sorted(gaps)
        lines += ["", "For each gap: `scrat tasks log \"what was done\" --date DAY --repo REPO`, from a folder of the org."]
    return "\n".join(lines)
