"""Claims: which session edits which checkout now, so that two sessions do not edit one checkout. `scrat claims` lists
them. Standard library only; no git process, no network: the hooks call this.

- The first edit of a session in a checkout makes its claim: the folder, the branch, the first and the last edit. One
  small file for each session in the state folder of this device (never in git).
- A claim ends with its session (the SessionEnd hook), or some hours after the last edit: [claims] hours, default 4.
- Two worktrees of one repo are two checkouts: no conflict. A docs repo inside a code repo is a checkout of its own.
- It warns, once for each other session, and never refuses: the start hook, and the session that came second at its
  edit. Only edits with the edit tools count, not a shell command that writes a file. Subagents share the claim of
  their session.
"""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import time

from . import repo_map
from . import worklog

HOURS = 4


def folder():
    return worklog.state_dir() / "claims"


def file_of(session):
    return folder() / f"{hashlib.sha256(str(session).encode()).hexdigest()[:16]}.json"


def checkout_of(path):
    """The nearest folder upward with a .git (a folder, or a file in a worktree), or None."""
    path = Path(path)
    return next((p for p in (path, *path.parents) if (p / ".git").exists()), None)


def branch_of(top):
    """The branch of a checkout from its HEAD file, or "" (a detached HEAD, a bad file)."""
    git = Path(top) / ".git"
    try:
        if git.is_file():
            git = Path(top) / git.read_text(encoding="utf-8").partition("gitdir:")[2].strip()
        return (git / "HEAD").read_text(encoding="utf-8").partition("ref: refs/heads/")[2].strip()
    except OSError:
        return ""


def limit(cfg):
    hours = (cfg.get("claims") or {}).get("hours", HOURS)
    return (hours if isinstance(hours, (int, float)) and hours > 0 else HOURS) * 3600


def read(file):
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        return data if isinstance(data.get("tops"), dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def write(session, data):
    file = file_of(session)
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_name(f"{file.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, file)


def live(cfg, now=None):
    """[(claim id, folder, claim)] with an edit inside the limit, the newest first."""
    now, out = now or time.time(), []
    for file in folder().glob("*.json") if folder().is_dir() else []:
        out += [(file.stem, top, claim) for top, claim in read(file).get("tops", {}).items()
                if now - claim.get("last", 0) <= limit(cfg)]
    return sorted(out, key=lambda row: -row[2]["last"])


def others(session, top, cfg, now=None):
    return [(cid, claim) for cid, where, claim in live(cfg, now) if where == str(top) and cid != file_of(session).stem]


def cared(top, cfg):
    """False for a repo of an org that the developer does not care about. It runs git: only after a conflict."""
    project = repo_map.find_project(top, cfg, {})
    return project is not None and project.org != "skip"


def ago(seconds):
    minutes = int(seconds // 60)
    return f"{minutes} min ago" if minutes < 60 else f"{minutes // 60} h {minutes % 60} min ago"


def text(top, claim, now):
    branch = f" on the branch {claim['branch']}" if claim.get("branch") else ""
    return (f"Another session edits this checkout{branch} (last edit {ago(now - claim['last'])}): {top}. Do not edit the "
            "same files. Work in your own worktree (git worktree add -b BRANCH ../NAME), or ask the owner. "
            "scrat claims lists the sessions.")


def edit(session, path, cfg, now=None):
    """PostToolUse of an edit: keep the claim. Returns the warning for the session that came second, or None."""
    now, top = now or time.time(), checkout_of(path)
    if not session or top is None:
        return None
    data = read(file_of(session)) or {"tops": {}, "told": []}
    claim = data["tops"].get(str(top))
    if claim is None or now - claim.get("last", 0) > limit(cfg):
        claim = {"since": now}
    data["tops"][str(top)] = claim = {**claim, "last": now, "branch": branch_of(top)}
    warning = None
    for cid, other in others(session, top, cfg, now):
        mark = f"{cid}:{top}"
        if other.get("since", 0) <= claim["since"] and mark not in data.setdefault("told", []) and cared(top, cfg):
            data["told"].append(mark)
            warning = warning or text(top, other, now)
    write(session, data)
    return warning


def start_line(session, project, cfg, now=None):
    """One line for the start hook when another session edits this checkout, else ""."""
    now, top = now or time.time(), Path(os.path.realpath(project.top))
    if project.org == "skip":
        return ""
    found = others(session, top, cfg, now)
    return text(top, found[0][1], now) if found else ""


def end(session):
    """SessionEnd: the claim of the session ends."""
    if session:
        file_of(session).unlink(missing_ok=True)


def report(cfg, now=None):
    now = now or time.time()
    rows = live(cfg, now)
    if not rows:
        return "No session edits a checkout now."
    count = {}
    for _, top, _ in rows:
        count[top] = count.get(top, 0) + 1
    lines = ["| Checkout | Branch | Session | Since | Last edit | |", "| --- | --- | --- | --- | --- | --- |"]
    lines += [f"| {top} | {claim.get('branch') or '-'} | {cid[:8]} | {datetime.fromtimestamp(claim['since']):%H:%M} | "
              f"{ago(now - claim['last'])} | {'two sessions or more' if count[top] > 1 else ''} |" for cid, top, claim in rows]
    return "\n".join(lines)


def clean(cfg, now=None):
    """Delete the files with no live claim. Returns the count."""
    keep, count = {cid for cid, _, _ in live(cfg, now)}, 0
    for file in folder().glob("*.json") if folder().is_dir() else []:
        if file.stem not in keep:
            file.unlink(missing_ok=True)
            count += 1
    return count
