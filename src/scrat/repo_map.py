"""The config of scrat, and the project and org of a folder. Standard library only.

The home is the private notes repo: `scrat --home PATH`, else the environment variable SCRAT_HOME, else the first
folder from the current one upward that holds a config file, else ~/.scrat (the home of each device, like ~/.claude).

scrat.toml (in git) holds the orgs and the [remotes] rules, which are the same on every machine. scrat.local.toml
(git-ignored) holds work_root, device, unmatched, [groups] and [repos] of this machine. The local file wins: each of
its keys replaces the same key of the shared file. For one release, the old names tasks-map.toml and
tasks-map.local.toml are read when the new ones are missing.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import socket
import subprocess
import tomllib

SHARED_NAMES = ("scrat.toml", "tasks-map.toml")
LOCAL_NAMES = ("scrat.local.toml", "tasks-map.local.toml")
REMOTE = re.compile(r"(?:https?://(?:[^@/]+@)?|ssh://(?:[^@/]+@)?|[^@/]+@)?([a-z0-9.-]+)[:/]([^?#]+?)(?:\.git)?/?$", re.I)


def default_home():
    """~/.scrat: the home of scrat on each device when SCRAT_HOME is not set (Windows: %USERPROFILE%\\.scrat)."""
    return Path.home() / ".scrat"


def find_home(cwd=None, env=None):
    """The notes repo: SCRAT_HOME, else the nearest folder upward with a config file, else ~/.scrat."""
    env = os.environ if env is None else env
    if env.get("SCRAT_HOME"):
        return Path(env["SCRAT_HOME"]).expanduser().resolve()
    here = Path(cwd or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if any((folder / name).is_file() for name in SHARED_NAMES + LOCAL_NAMES):
            return folder
    return default_home()


def config_paths(home, env=None):
    """(the shared config, the local config): the first name that exists, else the new name.
    SCRAT_MAP and SCRAT_LOCAL_MAP replace them (tests only)."""
    env = os.environ if env is None else env
    def pick(names, variable):
        if env.get(variable):
            return Path(env[variable])
        return next((home / n for n in names if (home / n).is_file()), home / names[0])
    return pick(SHARED_NAMES, "SCRAT_MAP"), pick(LOCAL_NAMES, "SCRAT_LOCAL_MAP")


ROOT = find_home()
KNOWLEDGE = ROOT / "knowledge"
MAP, LOCAL_MAP = config_paths(ROOT)


def missing_home():
    """Why the home cannot be used, or '' when it has its config. A moved or deleted home leaves an old SCRAT_HOME: an
    install there writes hooks that point to a folder with no notes."""
    if MAP.is_file():
        return ""
    return (f"No file {MAP}, so {ROOT} is not a scrat home. Give the right folder with --home or SCRAT_HOME, "
            "or run `scrat init` to make one.")


@dataclass
class Project:
    top: Path            # git top level of the project (the outer repo for a nested docs repo)
    key: str             # host/owner/repo, or local/<path under the work root>
    name: str            # short repo name
    org: str | None      # org key, "skip", or None when the map has no answer
    calendar: Path | None


def git(path, *args):
    out = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, timeout=5)
    return out.stdout.strip() if out.returncode == 0 else ""


def merge(base, top):
    """A copy of base with each key of top in its place; tables merge key by key."""
    out = dict(base)
    for key, value in top.items():
        out[key] = merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def docs_rows(cfg):
    """The config with each [docs] row as a path, and the GitHub repos of the rows in "docs_repos". A row is a path
    under work_root, or { path = "...", repo = "OWNER/NAME" }. A row with no path is left out (scrat doctor names it)."""
    table = cfg.get("docs")
    if not isinstance(table, dict):
        return cfg
    paths, named = {}, {}
    for key, row in table.items():
        path, repo = (row.get("path"), row.get("repo")) if isinstance(row, dict) else (row, None)
        if not isinstance(path, str) or not path:
            continue
        paths[key] = path
        if isinstance(repo, str) and "/" in repo:
            named[key] = repo
    return {**cfg, "docs": paths, "docs_repos": named}


def docs_repo(cfg, key, owner):
    """OWNER/NAME of a [docs] key: the repo of its row, else the key under the given owner."""
    return cfg.get("docs_repos", {}).get(key) or f"{owner}/{key}"


def docs_key(cfg, owner, name):
    """The [docs] key of a GitHub repo, or None. A row that names its repo matches owner and name; else the name."""
    named = cfg.get("docs_repos", {})
    want = f"{owner}/{name}".lower()
    found = next((key for key, repo in named.items() if repo.lower() == want), None)
    return found or (name if name in cfg.get("docs", {}) and name not in named else None)


def load_maps():
    """(the merged map, the local map). The merged map is the shared map with the local map on top."""
    shared = tomllib.loads(MAP.read_text(encoding="utf-8")) if MAP.exists() else {}
    local = tomllib.loads(LOCAL_MAP.read_text(encoding="utf-8")) if LOCAL_MAP.exists() else {}
    return docs_rows(merge(shared, local)), docs_rows(local)


def device_name(local):
    name = local.get("device") or socket.gethostname().split(".")[0]
    return re.sub(r"[^A-Za-z0-9_-]", "-", name).lower() or "device"


def project_top(folder):
    top = git(folder, "rev-parse", "--show-toplevel")
    if not top:
        return None
    top = Path(top).resolve()
    outer = git(top.parent, "rev-parse", "--show-toplevel")   # a docs repo nested in a source repo
    return Path(outer).resolve() if outer else top


def remote_key(top):
    names = git(top, "remote").split()
    name = next((n for n in ("upstream", "origin") if n in names), names[0] if len(names) == 1 else None)
    url = git(top, "remote", "get-url", name) if name else ""
    match = REMOTE.match(url)
    if not match:
        return None
    host, path = match.group(1).lower(), match.group(2).lower().strip("/")
    return f"{host}/{path}" if "/" in path else None


def find_project(folder, shared=None, local=None):
    if shared is None:
        shared, local = load_maps()
    cfg = merge(shared, local)
    top = project_top(Path(folder))
    if top is None:
        return None
    work_root = Path(cfg.get("work_root", Path.home())).expanduser().resolve()
    rel = top.relative_to(work_root).as_posix() if top.is_relative_to(work_root) else None
    key = remote_key(top) or f"local/{rel or top.name}"
    remotes = cfg.get("remotes", {})
    by_remote = remotes.get("/".join(key.split("/")[:2]), remotes.get(key.split("/")[0]))
    if rel and rel in cfg.get("repos", {}):
        org = cfg["repos"][rel]
    elif by_remote == "skip":                 # an old or outside remote is never traced
        org = "skip"
    elif rel and "/" in rel and rel.split("/")[0] in cfg.get("groups", {}):
        org = cfg["groups"][rel.split("/")[0]]
    else:
        org = by_remote
    if org is None and cfg.get("unmatched", "ask") != "ask":
        org = cfg["unmatched"]                # "skip", or an org key for every repo with no rule
    calendar = None
    if org and org != "skip":
        folder_name = cfg.get("orgs", {}).get(org, {}).get("calendar")
        calendar = ROOT / folder_name if folder_name else None
    return Project(top=top, key=key, name=key.rsplit("/", 1)[-1], org=org, calendar=calendar)


def index_note(project):
    note = KNOWLEDGE / "repos" / project.key / "index.md"
    return note if note.is_file() else None


def private_rules(key):
    """The developer's own rules file of a repo in the home (agents/repos/HOST/OWNER/REPO.md), or None. For a team that
    does not want a CLAUDE.md in its repo."""
    file = (ROOT / "agents" / "repos" / f"{key}.md").resolve()
    return file if file.is_relative_to((ROOT / "agents" / "repos").resolve()) and file.is_file() else None


def linked_notes(index):
    """Knowledge-relative paths of the Basic Memory notes that a repo index note links."""
    text = index.read_text(encoding="utf-8")
    return re.findall(r"^- Basic Memory: `bm_read` in `main`: `([^`]+)`", text, re.M)


def note_summary(path):
    """The '## Summary' paragraph of a design hub note, or None."""
    file = KNOWLEDGE / path
    if not file.is_file():
        return None
    match = re.search(r"^## Summary\s*\n\n(.+?)(?:\n\n|\Z)", file.read_text(encoding="utf-8"), re.S | re.M)
    return " ".join(match.group(1).split()) if match else None
