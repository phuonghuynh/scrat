"""The device sync at session start. Standard library only.

The start hook calls start_background() at each session start. It starts `scrat --home HOME sync` in the background
once a local day, and never waits. After new commits, a person runs `scrat sync` by hand: the same steps at once.
1. Pull: `git pull --ff-only` in the notes repo, on the branch main with an upstream. A pull that cannot fast-forward
   changes nothing; its error goes to the state file.
2. Apply, in a new process: the scrat hooks when hook_setup.drift() finds drift (the install keeps a backup of
   settings.json), and the agent-file links that are missing or broken (a file that differs is never replaced).
3. State: <state dir>/setup/sync.json: times, the commits pulled, what was applied, the error.
The next start hook shows one line from the state (note()), once for each sync.
Off: `auto_sync = false` in scrat.local.toml, or SCRAT_NO_SYNC. The state dir is SCRAT_STATE_DIR, else
~/.claude/state.
"""
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import time

BRANCH = "main"


def state_file():
    base = os.environ.get("SCRAT_STATE_DIR")
    return (Path(base) if base else Path.home() / ".claude" / "state") / "setup" / "sync.json"


def read_state():
    try:
        return json.loads(state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(**fields):
    state = {**read_state(), **fields}
    path = state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def enabled(local):
    off = os.environ.get("SCRAT_NO_SYNC") or os.environ.get("SCRAT_NO_PULL")
    return not off and local.get("auto_sync", True) is not False


def scrat(home, *args):
    """The scrat command of this Python, for a child process."""
    return [sys.executable, "-m", "scrat", "--home", str(home), *args]


def start_background(home, local, now=None):
    """Start `scrat sync` at the first session start of a local day. Never waits. True when it started one."""
    now = now or time.time()
    last = read_state().get("started", 0)
    if not enabled(local) or (last and datetime.fromtimestamp(last).date() == datetime.fromtimestamp(now).date()):
        return False
    write_state(started=now)
    detach = {"creationflags": 0x00000008 | 0x00000200} if os.name == "nt" else {"start_new_session": True}
    subprocess.Popen(scrat(home, "sync"), cwd=str(home), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, **detach)
    return True


def git(root, *args, timeout=120):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout)


def pull(root):
    """(commit before, commit after, error or None). A pull that cannot fast-forward changes nothing."""
    head = git(root, "rev-parse", "HEAD").stdout.strip() or None
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if branch != BRANCH:
        return head, head, f"the branch is {branch or 'unknown'}, not {BRANCH}: no pull"
    if git(root, "rev-parse", "--abbrev-ref", "@{u}").returncode != 0:
        return head, head, "the branch has no upstream: no pull"
    out = git(root, "pull", "--ff-only", "--quiet")
    after = git(root, "rev-parse", "HEAD").stdout.strip() or head
    if out.returncode != 0:
        last = (out.stderr.strip().splitlines() or ["git pull failed"])[-1]
        return head, after, last[:200]
    return head, after, None


def apply(home, local_map):
    """Install the hooks when they drift (only when this version has them); make missing or broken agent-file links."""
    from . import agent_files, hook_setup, install
    applied = []
    if "hooks" in hook_setup.drift(home, local_map) and hook_setup.ready():
        try:
            install.write_hooks(home)
            applied.append("hooks")
        except (OSError, ValueError) as error:
            applied.append(f"hooks failed ({type(error).__name__})")
    agents = Path(home) / "agents"
    if agents.is_dir():
        report = agent_files.install(apply=True, agents=agents)
        made = [line for line in report if "-> make" in line or "-> fix" in line or "-> back up, then link" in line]
        if made:
            applied.append(f"{len(made)} agent files")
    return applied


@contextmanager
def single():
    """One sync at a time on a device (two sessions can start together). Yields False when another one runs."""
    path = state_file().with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        try:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                yield False
                return
        except ImportError:                   # Windows: no lock
            pass
        yield True


def run(home):
    with single() as mine:
        if not mine:
            return
        before, after, error = pull(home)
        commits = 0
        if before and after and before != after:
            commits = int(git(home, "rev-list", "--count", f"{before}..{after}").stdout.strip() or 0)
        out = subprocess.run(scrat(home, "sync", "--apply-only"), capture_output=True, text=True, timeout=300,
                             cwd=str(home))
        try:
            applied = json.loads(out.stdout or "{}").get("applied", [])
        except ValueError:
            applied = []
        if out.returncode != 0:
            applied.append(f"apply failed ({out.returncode})")
        write_state(finished=time.time(), commits=commits, applied=applied, error=error)


def note(local, now=None):
    """One line for the start hook about the last sync, once for each sync; '' when there is nothing to say."""
    if not enabled(local):
        return ""
    state = read_state()
    finished = state.get("finished")
    if not finished or finished <= state.get("shown", 0):
        return ""
    write_state(shown=finished)
    when = datetime.fromtimestamp(finished).strftime("%Y-%m-%d %H:%M")
    done = [f"pulled {state['commits']} commits"] if state.get("commits") else []
    done += [f"installed {item}" for item in state.get("applied", [])]
    if state.get("error"):
        return (f"scrat sync of {when}: {', '.join(done) + '; ' if done else ''}the pull stopped: "
                f"{state['error']}. Tell the user; do not discard local changes.")
    if done:
        return f"scrat sync of {when}: {', '.join(done)}. New hooks load in the next session."
    return ""
