"""`scrat install`: the hooks, the agent files and the recall rule of scrat on this device, and its local config.

Without --apply it shows the plan and changes nothing. With --apply:
- settings.json of Claude Code gets the scrat hooks, and SCRAT_HOME in its `env` (the notes repo for each command of
  the agent). Other hooks and keys stay. A backup comes first: settings.json.scrat.bak.
- The agent files of agents/ in the notes repo get their links. A file that differs changes only with --replace,
  after a backup.
- The recall rule goes into the global rules: agents/ of the notes repo when it has them, else the files of the user
  (the Codex file only when this device has Codex: its home folder or the `codex` command).
- A new scrat.local.toml (work_root, device) when the notes repo has no local config.
--remove takes the scrat hooks and the links out. --import copies the files of this device into agents/ once.
The hooks need the `hook` command of scrat: a version without it writes no hooks.
"""
import json
import os
from pathlib import Path
import shutil
import socket

from . import agent_files, hook_setup

RULE = """
## Repository memory before project work

Before planning or editing in a Git project, identify the source checkout's fetch remote
(prefer `upstream`, then `origin`, then its sole remote; ask if ambiguous). Never show
credentials from remote URLs. Normalize GitHub SSH/HTTPS URLs to lowercase
`https://github.com/owner/repo` without `.git`. In Basic Memory MCP project `main`,
use `bm_read` on `repos/github.com/owner/repo/index.md`, then read the relevant linked
notes and docs. Use the source repo, not a nested docs repo, for source-code tasks.
If memory is missing or offline, say so briefly and use local docs. Current code,
user instructions and approved docs take precedence over recalled notes. Never
publish organization docs, personal data, or credentials without authorization.
"""


def local_text(home):
    device = socket.gethostname().split(".")[0].lower() or "device"
    return ("# The folders of this device. Git ignores this file. Each key here replaces the same key of scrat.toml.\n"
            f'work_root = "{Path(home).parent.as_posix()}"   # the folder that holds your repos\n'
            f'device = "{device}"                       # the name of this device in the logs\n')


def write_settings(path, settings):
    path.parent.mkdir(parents=True, exist_ok=True)          # a new device may have no Claude folder yet
    if path.exists():
        shutil.copy2(path, path.with_name("settings.json.scrat.bak"))
    tmp = path.with_name("settings.json.scrat.tmp")
    tmp.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def hook_changes(home, add=True):
    """(settings path, the new settings, report lines) for an install (add) or a removal of the scrat hooks."""
    path = hook_setup.settings_path()
    settings = hook_setup.read_settings(path)
    hooks = settings.get("hooks", {}) or {}
    after = hook_setup.planned(hooks, home, add=add)
    old, new = hook_setup.signature(hooks), hook_setup.signature(after)
    def line(verb, hooks):
        return [f"hook {verb:<8}{e}{' (in the background)' if a else ''}: {c}"
                for e, _, c, a in sorted(hooks, key=str)]
    lines = line("keep", old & new) + line("remove", old - new) + line("add", new - old)
    env = settings.get("env") or {}
    env_after = hook_setup.planned_env(env, home, add)
    key, before, value = hook_setup.ENV_KEY, env.get(hook_setup.ENV_KEY), env_after.get(hook_setup.ENV_KEY)
    if before == value:
        lines += [f"env keep    {key}={value}"] if value else []
    else:
        verb = "add" if before is None else "change" if value else "remove"
        lines.append(f"env {verb:<8}{key}" + (f"={value}" if value else ""))
    new = {**settings, "hooks": after, "env": env_after}
    if not env_after:
        new.pop("env")
    return path, new, lines


def write_hooks(home):
    path, settings, _ = hook_changes(home)
    write_settings(path, settings)


def rule_targets(home, which=shutil.which):
    managed = [Path(home) / "agents" / "claude" / "CLAUDE.md", Path(home) / "agents" / "codex" / "AGENTS.md"]
    if all(f.is_file() for f in managed):
        return managed            # the agent files bring these to each device
    targets = [agent_files.claude_home() / "CLAUDE.md"]
    codex = agent_files.codex_home() / "AGENTS.md"
    if codex.parent.is_dir() or which("codex"):         # no Codex file on a device with no Codex
        targets.append(codex.with_name("AGENTS.override.md") if codex.with_name("AGENTS.override.md").exists()
                       else codex)
    return targets


def has_rule(file):
    """True when the file has the recall rule: the text of scrat, or the user's own words with its two commands (the
    tool and the path of the index note). A second copy would only cost context."""
    text = file.read_text(encoding="utf-8") if file.is_file() else ""
    return RULE.strip() in text or ("bm_read" in text and "repos/github.com/owner/repo/index.md" in text)


def add_rule(file):
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a", encoding="utf-8") as out:
        out.write("\n" + RULE)


def run(home, local_map, apply=False, replace=False, remove=False, import_home=False):
    """The report lines. Without apply it changes nothing."""
    home, agents = Path(home), Path(home) / "agents"
    if import_home:
        return agent_files.import_home(apply, agents=agents) or ["Nothing to import."]
    lines = []
    if remove or hook_setup.ready():
        path, settings, changes = hook_changes(home, add=not remove)
        lines += [f"Settings: {path}", *changes]
        if apply and changes and any(not c.startswith(("hook keep", "env keep")) for c in changes):
            write_settings(path, settings)
    else:
        lines.append("hooks: this version of scrat has no `hook` command yet, so it writes no hooks")
    if agents.is_dir():
        lines += agent_files.remove(apply, agents=agents) if remove else agent_files.install(apply, replace, agents)
    if not remove:
        for file in rule_targets(home):
            has = has_rule(file)
            lines.append(f"recall rule {'keep' if has else 'add'}: {file}")
            if apply and not has:
                add_rule(file)
        from . import notes_import, notes_pointer, repo_map
        lines.append(notes_import.install_hook(home, apply))
        cfg, _ = repo_map.load_maps()
        lines += notes_pointer.run(cfg, home, agent_files.claude_home(), apply)
        if not Path(local_map).is_file():
            target = home / "scrat.local.toml"
            lines.append(f"new {target.name}:\n{local_text(home)}")
            if apply:
                target.write_text(local_text(home), encoding="utf-8")
    done = "Written. New sessions load the hooks." if hook_setup.ready() and not remove else "Written."
    lines.append(done if apply else "Preview only. Add --apply to write.")
    return lines
