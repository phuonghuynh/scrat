"""Day grants for credentials. Standard library only.

The owner can allow credential names for one session until 23:59 today, so that the guard does not ask again
for each `scrat creds run` of those names (owner request, 2026-12-15).

1. An agent runs `scrat creds run --today NAME -- CMD`. The guard asks the owner, with the day grant in the prompt
   text, and keeps a mark for that tool call (its tool_use_id).
2. Claude Code runs the command only after the owner approves. Then the PostToolUse hook (scrat hook record)
   turns the mark into a grant: the names, the hashed session ID and the end (23:59:59 local time of that day).
   A denied prompt runs no PostToolUse hook, so its mark never becomes a grant.
3. In that session, a later run of granted names gets no guard prompt. The owner sees a one-line notice, and
   Claude Code's other permission rules still apply to the command.

`scrat creds grants` lists the grants; `scrat creds grants --revoke [NAME ...]` ends them. The guard refuses agent
commands, reads and edits that name these files. Events (asked, granted, used, revoked) go to
grants-YYYY-MM.jsonl: names, hashed session IDs and times, no commands and no values.
"""
import contextlib
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re

FILE = "creds-grants.json"
PROTECT = "creds-grants.*"              # the grants file, its lock and its temp file
NAME = re.compile(r"[a-z0-9][a-z0-9/_.-]*")
TODAY = "--today"


def state_dir():
    return Path(os.environ.get("SCRAT_SECRETS_STATE") or Path.home() / ".claude" / "state" / "secrets")


def now_here():
    return datetime.now().astimezone()


def session_key(session_id):
    return hashlib.sha256(str(session_id).encode()).hexdigest()[:16] if session_id else None


def end_of_day(now):
    return now.replace(hour=23, minute=59, second=59, microsecond=0)


def until(row):
    """The end of a grant or a mark, or None when it is not a time with a zone."""
    try:
        end = datetime.fromisoformat(row["until"])
    except (KeyError, TypeError, ValueError):
        return None
    return end if end.tzinfo else None


@contextlib.contextmanager
def locked():
    """One writer at a time (parallel tool calls run parallel hooks)."""
    folder = state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / (FILE + ".lock"), "a", encoding="utf-8") as handle:
        try:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        except ImportError:                 # Windows: no lock; the write is still atomic
            pass
        yield


def load(now):
    """The grants and the marks that have not ended."""
    try:
        state = json.loads((state_dir() / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    state = state if isinstance(state, dict) else {}

    def live(rows):
        return [r for r in rows if isinstance(r, dict) and (end := until(r)) and end >= now] \
            if isinstance(rows, list) else []
    return {"grants": live(state.get("grants")), "pending": live(state.get("pending"))}


def save(state):
    path = state_dir() / FILE
    temp = path.with_name(FILE + ".tmp")
    temp.write_text(json.dumps(state, indent=1) + "\n", encoding="utf-8")
    os.replace(temp, path)


def log(event, names, session, now):
    row = {"time": now.isoformat(timespec="seconds"), "event": event, "names": names, "session": session}
    state_dir().mkdir(parents=True, exist_ok=True)
    with open(state_dir() / f"grants-{now:%Y-%m}.jsonl", "a", encoding="utf-8") as out:
        out.write(json.dumps(row) + "\n")


def granted(session, now=None):
    """The names that this session can use with no guard prompt. Empty on any error: then the guard asks."""
    if not session:
        return set()
    try:
        return {g["name"] for g in load(now or now_here())["grants"] if g.get("session") == session}
    except Exception:
        return set()


def ask_mark(key, session, names, now=None):
    """PreToolUse: the guard asks for a `--today` run. Keep a mark until the owner approves (or the day ends)."""
    now = now or now_here()
    with locked():
        state = load(now)
        state["pending"] = [p for p in state["pending"] if p.get("key") != key] + [
            {"key": key, "session": session, "names": names, "asked": now.isoformat(timespec="seconds"),
             "until": end_of_day(now).isoformat(timespec="seconds")}]
        save(state)
    log("asked", names, session, now)


def confirm(data, now=None):
    """PostToolUse: the tool call ran, so the owner approved it. Its mark becomes a grant. Returns the names."""
    key, session = data.get("tool_use_id"), session_key(data.get("session_id"))
    if not key or not session or not (state_dir() / FILE).is_file():
        return []
    now = now or now_here()
    with locked():
        state = load(now)
        mark = next((p for p in state["pending"] if p.get("key") == key and p.get("session") == session), None)
        if mark is None:
            return []
        state["pending"].remove(mark)
        names = [n for n in mark.get("names", []) if isinstance(n, str) and NAME.fullmatch(n)]
        state["grants"] = [g for g in state["grants"] if not (g.get("session") == session and g.get("name") in names)]
        state["grants"] += [{"name": n, "session": session, "since": now.isoformat(timespec="seconds"),
                             "until": mark["until"]} for n in names]
        save(state)
    log("granted", names, session, now)
    return names


def active(now=None):
    return load(now or now_here())["grants"]


def revoke(names=None, now=None):
    """End the grants of the names (all grants when names is empty) and their marks. Returns the ended grants."""
    now = now or now_here()
    with locked():
        state = load(now)
        ended = [g for g in state["grants"] if not names or g.get("name") in names]
        state["grants"] = [g for g in state["grants"] if g not in ended]
        state["pending"] = [p for p in state["pending"] if names and not set(p.get("names", [])) & set(names)]
        save(state)
    if ended:
        log("revoked", sorted({g["name"] for g in ended}), None, now)
    return ended
