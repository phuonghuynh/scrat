"""The finish check of the task calendar: a session that changed a repo updates its tasks, or says why not.

- record (PostToolUse): an Edit or Write in a tracked repo sets the mark of the repo. A `scrat tasks log|add|done|move`
  command clears the mark of the repo of each task line that it prints. `scrat hook ack --reason` clears all.
  Until the notes repo moves to scrat, the older script forms `tasks.py` and `agent_hook.py` count too.
- finish (Stop): blocks the end of a reply while a repo has a mark, or while its `git status --porcelain` differs
  from the last task update (edits by shell commands). It never blocks twice in a row (`stop_hook_active`).
- State: one small JSON file for each session, in the state folder; `clean` deletes the old ones.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

from . import calendar_md as cal
from . import repo_map
from . import worklog

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
HOME_OPT = r"""(?:\s+--home(?:=|\s+)(?:"[^"]*"|'[^']*'|\S+))?"""


def command(old, sub):
    """A pattern for `scrat [--home H] SUB` (scrat.EXE on Windows) or the older script name `old`."""
    return rf"""(?:{old}["']?|\bscrat(?i:\.exe)?["']?{HOME_OPT}\s+{sub})"""


def cli(sub):
    """The scrat command that the hook text gives to the agent: it names the notes repo, so it runs from any folder."""
    return f'scrat --home "{repo_map.ROOT.as_posix()}" {sub}'


TASK_WRITE = re.compile(command(r"tasks\.py\b", r"tasks\b") + r"[^\n;&|]*?\s(log|add|done|move)\b")
ACK = re.compile(command(r"agent_hook\.py", "hook")
                 + r"\s+ack\b[^\n;&|]*?--reason[ =](?:\"([^\"]*)\"|'([^']*)'|([^\s\"';&|]+))")
PRINTED = re.compile(r"^\S[^\n]*?: (- \[[ x]\] [^\n]+)$", re.M)       # "<file>: <task line>" from scrat tasks
KEEP_DAYS = 7
FILES_SHOWN = 5
TASKS_SHOWN = 5
VERDICTS_SHOWN = 8
TASKS_CLI = cli("tasks")
HOOK_CLI = cli("hook")


def sessions_dir():
    return worklog.state_dir() / "sessions"


def state_path(session):
    return sessions_dir() / f"{hashlib.sha256(str(session).encode()).hexdigest()[:16]}.json"


@contextmanager
def locked(session):
    """One writer at a time for the state of a session (parallel tool calls run parallel hooks)."""
    path = state_path(session).with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        try:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        except ImportError:                 # Windows: no lock yet
            pass
        yield


def load(session):
    try:
        return json.loads(state_path(session).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"repos": {}, "log": [], "blocks": 0}


def save(session, state):
    path = state_path(session)
    state["updated"] = time.time()
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def status_hash(top):
    try:
        out = subprocess.run(["git", "-C", str(top), "status", "--porcelain"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return hashlib.sha256(out.stdout.encode()).hexdigest()[:16] if out.returncode == 0 else None


def is_ignored(top, path):
    out = subprocess.run(["git", "-C", str(top), "check-ignore", "-q", str(path)], capture_output=True, timeout=5)
    return out.returncode == 0


def calendars(cfg):
    """(org, calendar folder, kept in the worklog) for each org of the map."""
    settings = worklog.settings(cfg)
    on_github = settings.orgs if settings else {}
    return [(org, Path(os.path.realpath(repo_map.ROOT / spec["calendar"])), org in on_github)
            for org, spec in cfg.get("orgs", {}).items() if spec.get("calendar")]


def entry_of(project):
    return {"name": project.name, "org": project.org, "top": str(project.top),
            "calendar": str(project.calendar) if project.calendar else None,
            "mark": False, "edits": 0, "files": [], "hash": status_hash(project.top)}


def tracked(project):
    return project is not None and project.org not in (None, "skip")


def begin(data, project):
    """SessionStart: the git status of the session repo is the base for shell edits."""
    session = data.get("session_id")
    if not session or not tracked(project):
        return
    with locked(session):
        state = load(session)
        if project.key not in state["repos"]:
            state["repos"][project.key] = entry_of(project)
            save(session, state)


def existing(path):
    while not path.exists() and path != path.parent:
        path = path.parent
    return path if path.is_dir() else path.parent


def post_context(text):
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}


def record_edit(session, path, cfg):
    for org, folder, on_github in calendars(cfg):
        if path.is_relative_to(folder):
            if on_github:
                return post_context(f"{path.name} is a read copy of the GitHub worklog: the next scrat tasks pull "
                                    f"replaces this edit. Use {TASKS_CLI} add|done|move instead.")
            return record_update(session, lambda entry: entry["org"] == org, {"calendar": org})
    with locked(session):
        state = load(session)
        key = next((k for k, e in state["repos"].items() if path.is_relative_to(e["top"])), None)
        if key is None:
            project = repo_map.find_project(existing(path), cfg, {})
            if not tracked(project):
                return None
            key = project.key
            state["repos"].setdefault(key, entry_of(project))
        entry = state["repos"][key]
        if is_ignored(entry["top"], path):
            return None
        rel = path.relative_to(entry["top"]).as_posix() if path.is_relative_to(entry["top"]) else path.name
        entry["mark"], entry["edits"] = True, entry.get("edits", 0) + 1
        if rel not in entry["files"]:
            entry["files"] = (entry["files"] + [rel])[-FILES_SHOWN:]
        save(session, state)
    return None


def record_update(session, matches, note):
    """Clear the marks of the matching repos; their git status becomes the new base."""
    with locked(session):
        state = load(session)
        for entry in state["repos"].values():
            if matches(entry):
                entry["mark"], entry["files"], entry["edits"] = False, [], 0
                entry["hash"] = status_hash(entry["top"])
        state["log"] = (state.get("log", []) + [{"time": round(time.time()), **note}])[-50:]
        save(session, state)
    return None


def texts(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from texts(item)
    elif isinstance(value, list):
        for item in value:
            yield from texts(item)


def record_bash(session, command, response):
    ack = ACK.search(command)
    reason = next((g for g in ack.groups() if g), "").strip() if ack else ""
    if reason:
        return record_update(session, lambda entry: True, {"ack": reason[:300]})
    if not TASK_WRITE.search(command):
        return None
    repos = set()
    for text in texts(response):
        for line in PRINTED.findall(text):
            match = cal.TASK.match(line)
            if match:
                repos.add(match.group("repo"))
    if repos:
        return record_update(session, lambda entry: entry["name"] in repos, {"tasks": sorted(repos)})
    return None


def edited_path(data):
    """The real path of the file of an edit tool call, or None."""
    given = data.get("tool_input") or {}
    raw = given.get("file_path") or given.get("notebook_path")
    if data.get("tool_name") not in EDIT_TOOLS or not raw:
        return None
    path = Path(raw).expanduser()
    return Path(os.path.realpath(path if path.is_absolute() else Path(data.get("cwd") or os.getcwd()) / path))


def record(data, cfg):
    """PostToolUse. Returns the hook output, or None."""
    session, tool, given = data.get("session_id"), data.get("tool_name"), data.get("tool_input") or {}
    if not session:
        return None
    if tool in EDIT_TOOLS:
        path = edited_path(data)
        return record_edit(session, path, cfg) if path else None
    if tool == "Bash":
        return record_bash(session, given.get("command") or "", data.get("tool_response"))
    return None


def open_tasks(entry):
    if not entry.get("calendar"):
        return []
    tasks, _ = cal.load(entry["calendar"])
    mine = [t for t in tasks if not t.done and t.repo == entry["name"]]
    return sorted(mine, key=lambda t: (t.day is None, t.day or "", t.time or ""))


def verdict_lines(paths):
    """The context trace part of the block: the paths read with no verdict (D3: at most 8, no block of its own)."""
    if not paths:
        return []
    shown = ", ".join(paths[:VERDICTS_SHOWN]) + (f" … and {len(paths) - VERDICTS_SHOWN} more"
                                                  if len(paths) > VERDICTS_SHOWN else "")
    return ["Context trace: this session read these notes and docs pages with no verdict: " + shown + ".",
            f"- Judge them in one command: {HOOK_CLI} verdict \"PATH=ok\" \"PATH=stale:<reason>\" "
            "\"PATH=wrong:<reason>\" \"PATH=unused\" \"missing:<topic>\". ok: correct and used. stale: was true, "
            "the code or docs changed. wrong: never true. unused: read, not needed. missing: a fact no note had.",
            "- A reason is one line, 200 characters or less: no personal data, no secrets. Fix a stale or wrong "
            "note in this task when the fix is small."]


def message(pending, problems, on_github, unjudged=()):
    lines = ["scrat finish check: this reply changed repos after their last task update."]
    for entry, why in pending:
        lines.append(f"- {entry['name']} (org {entry['org']}): {why}.")
        tasks = open_tasks(entry)
        for task in tasks[:TASKS_SHOWN]:
            lines.append(f"  open: {task.id} {task.day.isoformat() if task.day else 'no date'} {task.text[:90]}")
        if len(tasks) > TASKS_SHOWN:
            lines.append(f"  … {len(tasks) - TASKS_SHOWN} more: {TASKS_CLI} list")
        if not tasks:
            lines.append("  open: none")
    where = " (this writes to the GitHub worklog)" if on_github else ""
    lines += ["Before the reply ends, do these from the repo folder, then tell the owner in one line:",
              f"- The reply finished work (built, fixed, reviewed, documented, decided){where}: log each piece, one "
              f"line each: {TASKS_CLI} log \"what was done\". The worklog shows only logged or closed "
              "work.",
              f"- The work ends, adds or moves a planned task: {TASKS_CLI} done t-xxxx | "
              "add \"text\" [--date YYYY-MM-DD] | move t-xxxx --date YYYY-MM-DD. Mark a task done only after the "
              "work is verified.",
              "- Only when no entry is needed (a typo, a date bump, a state or log file, or work in progress that an "
              f"open task covers): {HOOK_CLI} ack --reason \"<the open task ID, or why no entry>\". "
              "An ack never reaches the worklog."]
    if problems:
        lines.append(f"Fix these calendar problems ({TASKS_CLI} check): " + "; ".join(problems[:5]))
    return "\n".join(lines + verdict_lines(list(unjudged)))


def finish(data, cfg, unjudged=None):
    """Stop. Returns {"decision": "block", "reason": ...} once while work waits for a task update, else None.
    unjudged(state) gives the paths read with no verdict (reads.py); they join the block, never make one."""
    session = data.get("session_id")
    if not session or data.get("stop_hook_active"):
        return None
    with locked(session):
        state = load(session)
        pending = []
        for entry in state["repos"].values():
            if entry.get("mark"):
                files = ", ".join(entry["files"][-3:])
                pending.append((entry, f"{entry['edits']} edits after the last task update ({files})"))
            elif entry.get("hash") and status_hash(entry["top"]) not in (None, entry["hash"]):
                pending.append((entry, "its git status changed after the last task update "
                                       "(shell edits, or another session)"))
        folders = {entry["calendar"] for entry in state["repos"].values() if entry.get("calendar")}
        problems = [p for folder in sorted(folders) for p in cal.load(folder)[1]]
        if not pending and not problems:
            return None
        state["blocks"] = state.get("blocks", 0) + 1
        save(session, state)
        paths = unjudged(state) if unjudged else []
    github = {org for org, _, on in calendars(cfg) if on}
    return {"decision": "block", "reason": message(pending, problems, any(e["org"] in github for e, _ in pending),
                                                   paths)}


def clean(days=KEEP_DAYS, now=None):
    """Delete the session states older than `days`. Returns the count."""
    limit, count = (now or time.time()) - days * 86400, 0
    for path in sessions_dir().glob("*") if sessions_dir().is_dir() else []:
        if path.suffix in (".json", ".lock", ".tmp") and path.stat().st_mtime < limit:
            path.unlink()
            count += 1
    return count
