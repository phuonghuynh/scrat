"""The device sync at session start. Standard library only.

The start hook calls start_background() at each session start. It starts `scrat --home HOME sync` in the background
once a local day, and never waits. After new commits, a person runs `scrat sync` by hand: the same steps at once.
1. Pull: `git pull --ff-only` in the notes repo, on the branch main with an upstream. A pull that cannot fast-forward
   changes nothing; its error goes to the state file.
2. Apply, in a new process: the scrat hooks and SCRAT_HOME when hook_setup.drift() finds drift (the install keeps
   a backup of settings.json), and the agent-file links that are missing or broken (a file that differs is never replaced).
3. The kit: when `[kit] version` of scrat.toml names a tag and this device runs another version, it runs
   `uv tool install --force git+<source>@<tag>`. The new version loads in the next session. Not on Windows: the sync
   runs from the kit, and Windows cannot replace a running program. There the start hook gives the command to run.
4. State: <state dir>/setup/sync.json: times, the commits pulled, what was applied, the error.
The next start hook shows one line from the state (note()), once for each sync.
Off: `auto_sync = false` in scrat.local.toml, or SCRAT_NO_SYNC. The state dir is SCRAT_STATE_DIR, else
~/.claude/state.
"""
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import tomllib

BRANCH = "main"
SOURCE = "git+https://github.com/phuonghuynh/scrat"
WINDOWS = os.name == "nt"


def load(home):
    """The merged config of a notes repo (the local file wins). {} when it cannot be read."""
    from . import repo_map
    shared, local = repo_map.config_paths(Path(home))
    try:
        base = tomllib.loads(shared.read_text(encoding="utf-8")) if shared.is_file() else {}
        top = tomllib.loads(local.read_text(encoding="utf-8")) if local.is_file() else {}
    except (OSError, ValueError):
        return {}
    return repo_map.merge(base, top)


def pinned(cfg):
    """The tag of `[kit] version`, such as v0.1.1, or None."""
    tag = str((cfg.get("kit") or {}).get("version") or "").strip()
    return tag or None


def kit_drift(cfg, installed=None):
    """'' when this device runs the pinned kit version (or no version is pinned), else a short text."""
    from . import __version__
    tag, installed = pinned(cfg), installed or __version__
    if not tag or tag.lstrip("v") == installed:
        return ""
    return f"kit {installed}, pinned {tag}"


def kit_spec(cfg):
    """The uv source of the pinned kit version, such as git+https://github.com/phuonghuynh/scrat@v0.2.0. With
    `[kit] extras`, such as ["quality"], it is `scrat[quality] @ git+...`: a new install keeps the extras."""
    kit = cfg.get("kit") or {}
    url = f"{kit.get('source') or SOURCE}@{pinned(cfg)}"
    extras = [str(e).strip() for e in kit.get("extras") or [] if str(e).strip()]
    return f"scrat[{','.join(extras)}] @ {url}" if extras else url


def kit_command(cfg):
    """The command that installs the pinned kit version, for a person or an agent to run."""
    spec = kit_spec(cfg)
    return f"uv tool install --force {spec if ' ' not in spec else chr(34) + spec + chr(34)}"


def install_kit(cfg, run=subprocess.run, which=shutil.which, windows=WINDOWS):
    """Install the pinned kit version with uv. Returns the line for `applied`, or '' when nothing was due. On Windows
    it installs nothing (see the module text): the line names the command."""
    if not kit_drift(cfg):
        return ""
    tag, uv = pinned(cfg), which("uv")
    if windows:
        return f"kit {tag} not installed (Windows: run {kit_command(cfg)})"
    if not uv:
        return f"kit {tag} failed (no uv command)"
    try:
        out = run([uv, "tool", "install", "--force", kit_spec(cfg)], capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as error:
        return f"kit {tag} failed ({type(error).__name__})"
    return f"kit {tag}" if out.returncode == 0 else f"kit {tag} failed (uv exit {out.returncode})"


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
    """Install the hooks when they drift (only when this version has them), the pre-commit check of the notes repo
    when it is missing or old, the memory pointers of the imported folders; make missing or broken agent-file links."""
    from . import agent_files, hook_setup, install
    applied = []
    due = [d for d in hook_setup.drift(home, local_map) if d in ("hooks", hook_setup.ENV_KEY)]
    if due and hook_setup.ready():
        try:
            install.write_hooks(home)
            applied.append(" and ".join(due))
        except (OSError, ValueError) as error:
            applied.append(f"hooks failed ({type(error).__name__})")
    from . import notes_import
    if notes_import.hook_state(home) in ("add", "update"):
        try:
            notes_import.install_hook(home, apply=True)
            applied.append("the notes pre-commit check")
        except OSError as error:
            applied.append(f"the notes pre-commit check failed ({type(error).__name__})")
    from . import notes_pointer, repo_map
    try:
        pointed = notes_pointer.apply_missing(home, repo_map.load_maps()[0], agent_files.claude_home())
        if pointed:
            applied.append(f"{pointed} memory pointers")
    except (OSError, ValueError) as error:
        applied.append(f"the memory pointers failed ({type(error).__name__})")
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
        kit = install_kit(load(home))
        out = subprocess.run(scrat(home, "sync", "--apply-only"), capture_output=True, text=True, timeout=300,
                             cwd=str(home))
        try:
            applied = json.loads(out.stdout or "{}").get("applied", [])
        except ValueError:
            applied = []
        if out.returncode != 0:
            applied.append(f"apply failed ({out.returncode})")
        applied = ([kit] if kit else []) + applied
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
