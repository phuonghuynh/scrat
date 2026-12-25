"""`scrat doctor [part]`: one report on the parts of scrat on this device. Read only.

Parts: tools (git, uv, gh and its login, docker, claude), config (the home, its config files, the notes folder),
memory (the Docker daemon, the search container, the MCP server in Claude Code), hooks (the Claude Code hooks and the
agent files). Each row is ok, FAIL or skip, with the fix for a FAIL. The exit code is 1 when a row fails.
"""
from pathlib import Path
import shutil
import subprocess
import tomllib

from . import docs_home

PARTS = ("tools", "config", "memory", "hooks")
TOOLS = {"git": "https://git-scm.com/downloads", "uv": "https://docs.astral.sh/uv/getting-started/installation/",
         "gh": "https://cli.github.com/", "docker": "https://docs.docker.com/get-docker/",
         "claude": "https://docs.claude.com/en/docs/claude-code/setup"}


def _ok(run, args, timeout=15):
    """(exit code 0, stdout) of a command; a missing command or a timeout is a failure."""
    try:
        out = run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return False, ""
    return out.returncode == 0, out.stdout or ""


def tools(which=shutil.which, run=subprocess.run, cfg=None):
    from . import __version__, device_sync
    cfg = cfg or {}
    drift, tag = device_sync.kit_drift(cfg), device_sync.pinned(cfg)
    rows = [("tools", "scrat", not drift, f"{drift}: run {device_sync.kit_command(cfg)}" if drift else
             __version__ + (f" (pinned {tag})" if tag else ""))]
    for name, url in TOOLS.items():
        found = which(name)
        rows.append(("tools", name, bool(found), found or f"install it: {url}"))
    if which("gh"):
        ok, _ = _ok(run, ["gh", "auth", "status"])
        rows.append(("tools", "gh login", ok, "logged in" if ok else "run: gh auth login"))
    return rows


def docs_config(*files):
    """The [docs] rows and the [accounts] rows that scrat cannot use: a row for each problem, none when all are good."""
    rows = []
    for path in files:
        try:
            cfg = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue                                                # config() reports it
        for key, row in (cfg.get("docs") or {}).items():
            where, repo = (row.get("path"), row.get("repo")) if isinstance(row, dict) else (row, None)
            if not isinstance(where, str) or not where or (repo is not None and not docs_home.REPO.fullmatch(str(repo))):
                rows.append(("config", f"docs {key}", False,
                             f'fix {path.name}: a path, or {{ path = "...", repo = "OWNER/NAME" }}'))
        for org, table in (cfg.get("orgs") or {}).items():
            value = table.get("docs") if isinstance(table, dict) else None
            if value is not None and not (isinstance(value, str) and docs_home.OWNER.fullmatch(value)):
                rows.append(("config", f"docs home {org}", False, f'fix {path.name}: docs = "repo" or a GitHub owner'))
        for owner, login in (cfg.get("accounts") or {}).items():
            if not isinstance(login, str) or not docs_home.OWNER.fullmatch(login):
                rows.append(("config", f"account {owner}", False, f"fix {path.name}: OWNER = the gh login"))
    return rows


def config(home, shared, local):
    home = Path(home)
    rows = [("config", "home", home.is_dir(), str(home) if home.is_dir() else
             f"no folder {home}: run `scrat init`, or give --home or SCRAT_HOME")]
    if not home.is_dir():
        return rows
    rows.append(("config", "git repo", (home / ".git").exists(), "ok" if (home / ".git").exists() else
                 "the home is not a git repo: run `scrat init`"))
    for path, needed in ((shared, True), (local, False)):
        if not path.is_file():
            rows.append(("config", path.name, False if needed else None,
                         "missing: run `scrat init`" if needed else "none (optional: the folders of this device)"))
            continue
        try:
            tomllib.loads(path.read_text(encoding="utf-8"))
            rows.append(("config", path.name, True, "read"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
            rows.append(("config", path.name, False, f"fix the TOML: {error}"))
    rows += docs_config(shared, local)
    notes = home / "knowledge"
    rows.append(("config", "notes folder", notes.is_dir(), "ok" if notes.is_dir() else "run: scrat memory up"))
    return rows


def memory(home, cfg, run=subprocess.run, which=shutil.which):
    from . import memory as stack
    if not which("docker"):
        return [("memory", "docker", None, "skip: no docker command")]
    daemon, _ = _ok(run, ["docker", "info", "--format", "{{.ServerVersion}}"])
    rows = [("memory", "docker daemon", daemon, "running" if daemon else "start Docker Desktop or the Docker service")]
    if daemon:
        _, services = _ok(run, [*stack.compose(home, cfg), "ps", "--status", "running", "--services"], timeout=30)
        up = "memory" in services.split()
        rows.append(("memory", "search container", up, f"running ({stack.project_name(cfg)})" if up else
                     "run: scrat memory up"))
    if which("claude"):
        found, text = _ok(run, ["claude", "mcp", "get", "basic-memory"], timeout=30)
        mine = found and str(home) in text.replace("\\\\", "\\")
        rows.append(("memory", "Claude Code MCP", mine, "basic-memory registered" if mine else
                     "another basic-memory server is registered: review it" if found else
                     "run: scrat memory up --client claude"))
    else:
        rows.append(("memory", "Claude Code MCP", None, "skip: no claude command"))
    return rows


def hooks(home, local_map):
    from . import agent_files, hook_setup
    if not hook_setup.ready():
        return [("hooks", "Claude Code hooks", None, "skip: this version of scrat has no hook command yet")]
    missing = hook_setup.drift(home, local_map)
    rows = [("hooks", "Claude Code hooks", "hooks" not in missing,
             "installed" if "hooks" not in missing else "run: scrat install --apply")]
    agents = Path(home) / "agents"
    if agents.is_dir():
        off = agent_files.drift(agents)
        rows.append(("hooks", "agent files", not off, "in step" if not off else
                     f"{len(off)} not in step ({', '.join(f'{n} {s}' for _, n, s in off[:3])}): run scrat install"))
    return rows


def report(rows):
    """The text of the report and the exit code."""
    mark = {True: "ok", False: "FAIL", None: "skip"}
    width = max((len(f"{part} {name}") for part, name, _, _ in rows), default=0)
    lines = [f"{mark[ok]:<4}  {f'{part} {name}':<{width}}  {detail}" for part, name, ok, detail in rows]
    failed = sum(1 for row in rows if row[2] is False)
    lines.append(f"scrat doctor: {failed} problem(s)" if failed else "scrat doctor: all checks pass")
    return "\n".join(lines), (1 if failed else 0)


def run(part=None):
    from . import repo_map
    cfg, _ = repo_map.load_maps() if repo_map.MAP.is_file() else ({}, {})
    rows = []
    if part in (None, "tools"):
        rows += tools(cfg=cfg)
    if part in (None, "config"):
        rows += config(repo_map.ROOT, repo_map.MAP, repo_map.LOCAL_MAP)
    if part in (None, "memory"):
        rows += memory(repo_map.ROOT, cfg)
    if part in (None, "hooks"):
        rows += hooks(repo_map.ROOT, repo_map.LOCAL_MAP)
    return report(rows)
