"""The Claude Code hooks of scrat: the expected set, the install plan, and the device check.

`scrat install --apply` writes the set into the settings.json of Claude Code (CLAUDE_CONFIG_DIR wins). Each hook runs
`scrat --home HOME hook EVENT`. The check compares only the scrat hooks with the expected set, so other hooks and the
order of the groups do not matter. A hook of the older agent-memory scripts (hooks/agent_hook.py) counts as a scrat
hook, so an install replaces it. The install also sets SCRAT_HOME in the `env` of settings.json: Claude Code gives it
to each command of the agent, so a plain `scrat tasks log` finds the notes repo from any folder. Standard library
only; the check reads files only.
"""
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil

HOOK_EVENTS = {                                      # event: [(sub-command, matcher, run in the background)]
    "SessionStart": [("start", None, False)],
    "PreCompact": [("precompact", None, False)],
    "PostCompact": [("postcompact", None, False)],
    "PreToolUse": [("guard", "Bash|PowerShell|Read|Grep|Edit|Write|MultiEdit|NotebookEdit", False)],  # credentials guard
    "PostToolUse": [("record", "Edit|Write|MultiEdit|NotebookEdit|Bash|PowerShell", False),  # finish check, day grants
                    ("record", "Read|mcp__basic-memory__bm_read|mcp__basic-memory__bm_search", True)],  # context trace
    "PostToolUseFailure": [("failure", "Bash|PowerShell", False)],                    # the failure rules
    "Stop": [("finish", None, False)],
    "SessionEnd": [("end", None, False)],                                             # the claim of the session ends
}
OLD_MARK = "hooks/agent_hook.py"
ENV_KEY = "SCRAT_HOME"
COMMAND = re.compile(r'scrat(?:\.exe)?"? --home "[^"]*" hook \w+', re.IGNORECASE)   # Windows: scrat.EXE


def settings_path():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"


def ready():
    """True when this version of scrat has the `hook` command. Before it, an install writes no hooks."""
    return importlib.util.find_spec("scrat.agent_hook") is not None


def ours(hook):
    command = hook.get("command", "").replace("\\", "/")
    return OLD_MARK in command or bool(COMMAND.search(command))


def command_for(home, sub, which=shutil.which):
    scrat = (which("scrat") or "scrat").replace("\\", "/")
    # Known on Windows (2026-12-14): this form runs in Git Bash. A PowerShell-only PC is not checked and may need
    # another command form: fix it here when such a device shows the problem.
    return f'"{scrat}" --home "{Path(home).as_posix()}" hook {sub}'


def planned(hooks, home, which=shutil.which, add=True):
    """The hooks table after an install (add) or a removal (not add): every other hook kept."""
    out = dict(hooks)
    for event, entries in HOOK_EVENTS.items():
        groups = []
        for group in hooks.get(event, []) or []:
            kept = [h for h in group.get("hooks", []) if not ours(h)]
            if kept:
                groups.append({**group, "hooks": kept})
        for command, matcher, background in entries if add else []:
            hook = {"type": "command", "timeout": 10, "command": command_for(home, command, which)}
            group = {"matcher": matcher} if matcher else {}
            groups.append({**group, "hooks": [{**hook, "async": True} if background else hook]})
        if groups:
            out[event] = groups
        else:
            out.pop(event, None)
    return out


def env_value(home):
    return Path(home).as_posix()


def planned_env(env, home, add=True):
    """The env table after an install (add) or a removal: other keys kept; a removal takes out only this home."""
    out = dict(env or {})
    if add:
        out[ENV_KEY] = env_value(home)
    elif out.get(ENV_KEY) == env_value(home):
        out.pop(ENV_KEY)
    return out


def signature(hooks):
    """The scrat hooks of a hooks table: a set of (event, matcher, command, async)."""
    found = set()
    for event in HOOK_EVENTS:
        for group in hooks.get(event, []) or []:
            for hook in group.get("hooks", []):
                if ours(hook):
                    found.add((event, group.get("matcher"), hook.get("command", "").replace("\\", "/"),
                               bool(hook.get("async"))))
    return found


def read_settings(path=None):
    path = path or settings_path()
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def drift(home, local_map, which=shutil.which):
    """What this device misses: [] when it is in step. Never raises."""
    missing = []
    try:
        settings = read_settings()
        hooks = settings.get("hooks", {})
        if signature(hooks) != signature(planned(hooks, home, which)):
            missing.append("hooks")
        if (settings.get("env") or {}).get(ENV_KEY) != env_value(home):
            missing.append(ENV_KEY)
    except (OSError, ValueError, AttributeError):
        missing.append("hooks")
    if not Path(local_map).is_file():
        missing.append(Path(local_map).name)
    return missing
