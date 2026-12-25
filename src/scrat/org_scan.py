"""`scrat org scan NAME [--remote] [--apply ID...]`: what the repos of an org miss. Read only without --apply.

It gives facts, and one suggestion for each gap, with an ID such as app:docs. The developer picks by ID.
- Code does these with --apply: docs-home (the org's docs key), docs (a [docs] row, after a clone when the docs are
  not on this device), clone (a repo that is not on this device), skip (leave a repo out, on this device).
- An agent writes these, with the skill scrat-org-setup: docs-new, rules (CLAUDE.md) and map.
A suggestion for docs, rules or the map is for an active repo of the org only: not for an old repo (no commit for 1
year), an archived or retired one, a second checkout, or a repo of another owner.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import subprocess

from . import config_edit
from . import designs
from . import docs_home
from . import repo_map

OLD_DAYS = 365
WORKERS = 8
RULES = ("CLAUDE.md", ".claude/CLAUDE.md", "AGENTS.md")
PROOFS = ("package.json", "pyproject.toml", "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "build.gradle.kts",
          "composer.json", "Gemfile", "Makefile", "justfile", "Taskfile.yml")
CONTRACT = re.compile(r"(?:^|/)(?:[\w.-]*(?:openapi|swagger)[\w.-]*\.(?:ya?ml|json)|[\w.-]+\.schema\.json|[\w.-]+\.proto|"
                      r"schema\.graphql)$", re.I)
NOT_GITHUB = ("bitbucket.org", "gitlab.com")
BY_CODE = ("docs-home", "docs", "clone", "skip")


@dataclass
class Repo:
    name: str
    rel: str                        # the path under work_root
    key: str                        # host/owner/repo
    top: Path
    state: str = "active"           # active, old, archived, retired, copy, other owner, empty
    last: str = ""                  # the day of the last commit
    home: object = None             # docs_home.Home or None
    rules: str = ""
    proofs: list = field(default_factory=list)
    contracts: list = field(default_factory=list)


@dataclass
class Suggestion:
    id: str
    text: str
    rows: list = field(default_factory=list)        # rows of scrat.toml
    local: list = field(default_factory=list)       # rows of scrat.local.toml
    clone: object = None                            # a docs_home.Home, or ("host/owner", name, folder)


def owners(cfg, org):
    """The "host/owner" and "host" keys of an org."""
    return {key for key, name in cfg.get("remotes", {}).items() if name == org}


def folders(cfg, org):
    """The checkouts of an org by its group folders and [repos] rows, and the loose ones with its remote."""
    work, out = docs_home.work_root(cfg), []
    groups = [g for g, name in cfg.get("groups", {}).items() if name == org]
    for place in [work, *(work / g for g in groups)]:
        try:
            out += [p for p in sorted(place.iterdir()) if (p / ".git").exists()]
        except OSError:
            continue
    out += [work / rel for rel, name in cfg.get("repos", {}).items() if name == org and (work / rel / ".git").exists()]
    return list(dict.fromkeys(out))


def look(cfg, org, folder, today):
    """The Repo of a checkout, or None when it is not of the org. Files and local git only."""
    project = repo_map.find_project(folder, cfg, {})
    if project is None or project.org != org or Path(os.path.realpath(folder)) != project.top:
        return None
    work = Path(os.path.realpath(docs_home.work_root(cfg)))
    rel = project.top.relative_to(work).as_posix() if project.top.is_relative_to(work) else str(project.top)
    repo = Repo(project.name, rel, project.key, project.top)
    repo.last = repo_map.git(folder, "log", "-1", "--format=%cs")
    repo.home = docs_home.find(cfg, project)
    repo.rules = next((name for name in RULES if (folder / name).is_file()), "")
    if not repo.rules and repo_map.private_rules(project.key):
        repo.rules = "private file"
    repo.proofs = [name for name in PROOFS if (folder / name).is_file()]
    if (folder / ".github" / "workflows").is_dir():
        repo.proofs.append(".github/workflows")
    repo.contracts = [f for f in repo_map.git(folder, "ls-files").splitlines()
                      if CONTRACT.search(f) and not f.startswith("docs/")]
    retired = {str(k).lower().strip("/") for k in (cfg.get("notes") or {}).get("retired", [])}
    mine = owners(cfg, org)
    if project.key in retired:
        repo.state = "retired"
    elif mine and not project.key.startswith("local/") and not {"/".join(project.key.split("/")[:2]), project.key.split("/")[0]} & mine:
        repo.state = "other owner"
    elif not repo.last:
        repo.state = "empty"
    elif date.fromisoformat(repo.last) < today - timedelta(days=OLD_DAYS):
        repo.state = "old"
    return repo


def mark_copies(repos):
    """Two checkouts of one remote: the one with the name of the repo is the main one, the others are copies."""
    groups = {}
    for repo in repos:
        groups.setdefault(repo.key, []).append(repo)
    for same in groups.values():
        for repo in sorted(same, key=lambda r: (Path(r.rel).name.lower() != r.name, r.rel))[1:]:
            repo.state = "copy"


def split_owner(key):
    """(host, owner) of "host/owner"."""
    host, _, owner = key.partition("/")
    return host, owner


def env_of(cfg, key, run):
    """The environment of gh for "host/owner": the login of [accounts] on github.com, GH_HOST for another server."""
    host, owner = split_owner(key)
    return docs_home.gh_env(cfg, owner, run) if host == "github.com" else {**os.environ, "GH_HOST": host}


def github(cfg, key, run=subprocess.run):
    """{repo name: its row} of a "host/owner" on GitHub. The network is used here only."""
    owner = split_owner(key)[1]
    out = run(["gh", "repo", "list", owner, "--limit", "1000", "--json", "name,isArchived,pushedAt,isFork,isEmpty"],
              capture_output=True, text=True, env=env_of(cfg, key, run))
    if out.returncode != 0:
        raise SystemExit(f"gh could not list the repos of {key}: check gh auth status")
    return {row["name"].lower(): row for row in json.loads(out.stdout or "[]")}


def add_remote(repos, remote, today):
    """Archived repos, and a push that is newer than the last commit of this checkout."""
    for repo in repos:
        owner, _, name = repo.key.rpartition("/")
        row = remote.get(owner, {}).get(name)
        if not row:
            continue
        pushed = (row.get("pushedAt") or "")[:10]
        if row.get("isArchived") and repo.state in ("active", "old"):
            repo.state = "archived"
        elif repo.state == "old" and pushed and date.fromisoformat(pushed) >= today - timedelta(days=OLD_DAYS):
            repo.state = "active"


def row_for(repo, cfg):
    """The [docs] row of the docs of a repo that no row names, or None. A docs/ folder in the code repo gets a row
    only when it has a proposals board: the reviews read the boards of the rows."""
    home = repo.home
    if home is None or home.source == "row":
        return None
    own = (home.path / ".git").exists() or not home.present
    if not own and designs.board_path(home.path) is None:
        return None
    work = Path(os.path.realpath(docs_home.work_root(cfg)))
    real = Path(os.path.realpath(home.path))
    if not real.is_relative_to(work):
        return None
    if not home.repo:                                               # not on github.com: the path only
        return ("docs",), f"{repo.name}-docs", real.relative_to(work).as_posix()
    name = home.repo.split("/")[1]
    key = name if own else f"{name}-docs"
    if key in cfg.get("docs", {}):
        key = home.repo                                             # the same name in another org
    return ("docs",), key, {"path": real.relative_to(work).as_posix(), "repo": home.repo}


def suggest(cfg, org, repos, remote=None, map_text=None, hub=""):
    """[Suggestion] for an org. remote: {"host/owner": github()} or None. map_text: the text of its map, None with no map."""
    out, active = [], [r for r in repos if r.state == "active"]
    separate = Counter(r.home.repo.split("/")[0] for r in repos
                       if r.home and r.home.repo and r.home.present and (r.home.path / ".git").exists())
    if separate and "docs" not in (cfg.get("orgs", {}).get(org) or {}):
        owner, count = separate.most_common(1)[0]
        out.append(Suggestion("org:docs-home", f"{count} docs repos are in {owner}, and the org has no docs home: set "
                                               f'docs = "{owner}"', [(("orgs", org), "docs", owner)]))
    if map_text is None:
        out.append(Suggestion("org:map", f"No map of {org}: a page with its apps and which app calls which"
                              + (f" ({hub} is not there)" if hub else "")))
    for repo in active:
        home = repo.home
        row = row_for(repo, cfg)
        if home is None:
            out.append(Suggestion(f"{repo.name}:docs-new", "No docs: a docs/ folder with a start page"))
        elif not home.present:
            owner, _, name = (home.repo or "/").partition("/")
            known = remote.get(f"github.com/{owner.lower()}") if remote else None
            if known is not None and name.lower() not in known:
                out.append(Suggestion(f"{repo.name}:docs-new", f"No docs: {home.repo} does not exist yet"))
            else:
                out.append(Suggestion(f"{repo.name}:docs", f"Clone {home.repo} into {repo.rel}/docs"
                                      + ("" if known is not None else ", when it exists (--remote checks it)"),
                                      [row] if row else [], clone=home))
        elif row:
            out.append(Suggestion(f"{repo.name}:docs", f"Its docs are here, but no [docs] row names them: {home.repo or repo.rel}",
                                  [row]))
        if not repo.rules:
            out.append(Suggestion(f"{repo.name}:rules", "No CLAUDE.md or AGENTS.md. Proofs of its commands: "
                                  + (", ".join(repo.proofs) or "none found")))
        if map_text is not None and not re.search(rf"(?<![\w-]){re.escape(repo.name)}(?:-docs)?(?![\w-])", map_text, re.I):
            out.append(Suggestion(f"{repo.name}:map", "The map does not name it"))
    for repo in repos:
        if repo.state in ("old", "archived", "other owner"):
            why = {"old": f"last commit {repo.last}", "archived": "archived on GitHub",
                   "other owner": f"a repo of {'/'.join(repo.key.split('/')[:2])}"}[repo.state]
            out.append(Suggestion(f"{repo.name}:skip", f"Leave it out? {why}", local=[(("repos",), repo.rel, "skip")]))
    have = {repo.key for repo in repos}
    groups = [g for g, name in cfg.get("groups", {}).items() if name == org]
    for owner in sorted(remote or {}):
        if owner not in owners(cfg, org):
            continue                                                # a docs owner, not an owner of the code
        for name, row in sorted(remote[owner].items()):
            if f"{owner}/{name}" in have or row.get("isArchived") or row.get("isEmpty") or name.startswith("."):
                continue
            if not groups:
                continue                                            # no folder of the org to clone it into
            folder = docs_home.work_root(cfg) / groups[0] / row["name"]
            out.append(Suggestion(f"{name}:clone", f"Not on this device, last push {(row.get('pushedAt') or '')[:10]}",
                                  clone=(owner, row["name"], folder)))
    return out


def docs_cell(repo):
    if repo.home is None:
        return "none"
    if not repo.home.present:
        return "not on this device"
    return repo.home.repo if repo.home.repo and (repo.home.path / ".git").exists() else "in the repo"


def report(org, repos, suggestions, left_out=0):
    active = sum(r.state == "active" for r in repos)
    lines = [f"# Scan of {org}: {len(repos)} checkouts, {active} active"
             + (f"; {left_out} more in its folders are left out (skip or another org)" if left_out else ""), "",
             "| Repo | State | Last commit | Docs | Rules | Contracts |", "| --- | --- | --- | --- | --- | --- |"]
    for repo in sorted(repos, key=lambda r: (r.state != "active", r.state, r.rel)):
        contracts = ", ".join(repo.contracts[:2]) + (f" and {len(repo.contracts) - 2} more" if len(repo.contracts) > 2 else "")
        lines.append(f"| {repo.rel} | {repo.state} | {repo.last or '-'} | {docs_cell(repo)} | {repo.rules or 'none'} | "
                     f"{contracts or '-'} |")
    code = [s for s in suggestions if s.id.rsplit(":", 1)[1] in BY_CODE]
    if code:
        lines += ["", "## scrat can do these: --apply ID...", "", "| ID | What |", "| --- | --- |",
                  *(f"| {s.id} | {s.text} |" for s in code)]
    drafts = {}
    for item in suggestions:
        name, kind = item.id.rsplit(":", 1)
        if kind not in BY_CODE:
            drafts.setdefault(name, []).append(kind)
    if drafts:
        proofs = {r.name: ", ".join(r.proofs) or "-" for r in repos if r.state == "active"}
        lines += ["", "## An agent writes these: the skill scrat-org-setup", "",
                  "docs-new: no docs yet. rules: no CLAUDE.md or AGENTS.md. map: the map of the org does not name it, or "
                  "there is no map.", "", "| Repo | Missing | Files that prove its commands |", "| --- | --- | --- |",
                  *(f"| {name} | {', '.join(kinds)} | {proofs.get(name, '-')} |" for name, kinds in drafts.items())]
    if not suggestions:
        lines += ["", "Nothing is missing."]
    return lines


def do(cfg, picks, suggestions, run=subprocess.run):
    """Do the picked suggestions of the code. All IDs are checked before the first change."""
    by_id = {s.id: s for s in suggestions}
    for pick in picks:
        if pick not in by_id:
            raise SystemExit(f"{pick} is no suggestion of this scan. Nothing was done. (A clone suggestion needs --remote.)")
        if pick.rsplit(":", 1)[1] not in BY_CODE:
            raise SystemExit(f"{pick} needs an agent: use the skill scrat-org-setup. Nothing was done.")
    todo = [by_id[p] for p in dict.fromkeys(picks)]
    for path, rows in ((repo_map.MAP, [r for s in todo for r in s.rows]), (repo_map.LOCAL_MAP, [r for s in todo for r in s.local])):
        if rows:                                                    # refuse a bad edit before the first clone
            config_edit.edited(path.read_text(encoding="utf-8") if path.is_file() else "", rows)
    lines = []
    for item in todo:
        if isinstance(item.clone, docs_home.Home):
            docs_home.clone(cfg, item.clone, run)
            lines.append(f"Cloned {item.clone.repo} into {item.clone.path}")
        elif item.clone:
            owner, name, folder = item.clone
            name = f"{owner.removeprefix('github.com/')}/{name}"
            if folder.exists():
                raise SystemExit(f"{folder} is there already: {item.id} was not done")
            out = run(["gh", "repo", "clone", name, str(folder)], capture_output=True, text=True,
                      env=env_of(cfg, owner, run))
            if out.returncode != 0:
                raise SystemExit(f"gh could not clone {name}")
            lines.append(f"Cloned {name} into {folder}")
        for path, rows in ((repo_map.MAP, item.rows), (repo_map.LOCAL_MAP, item.local)):
            if rows:
                config_edit.write(path, rows)
                lines += [f"Wrote: {path.name} [{'.'.join(t)}] {k} = {config_edit.toml(v)}" for t, k, v in rows]
    return lines


def scan(cfg, org, with_remote=False, today=None, run=subprocess.run):
    """([Repo], [Suggestion]) of an org."""
    today = today or date.today()
    if org == "skip" or org not in cfg.get("orgs", {}):
        raise SystemExit(f"No org {org} in scrat.toml. Orgs: {', '.join(cfg.get('orgs', {})) or 'none'}. "
                         "Add it: scrat org add NAME")
    with ThreadPoolExecutor(WORKERS) as pool:
        repos = [r for r in pool.map(lambda f: look(cfg, org, f, today), folders(cfg, org)) if r]
    mark_copies(repos)
    remote = None
    if with_remote:
        names = {key for key in owners(cfg, org) if "/" in key and key.split("/")[0] not in NOT_GITHUB}
        if docs_owner := docs_home.org_owner(cfg, org):
            names.add(f"github.com/{docs_owner.lower()}")
        remote = {name: github(cfg, name, run) for name in sorted(names)}
        add_remote(repos, remote, today)
    hub = (cfg["orgs"][org] or {}).get("hub", "")
    file = repo_map.KNOWLEDGE / hub if hub else None
    text = file.read_text(encoding="utf-8") if file and file.is_file() else None
    return repos, suggest(cfg, org, repos, remote, text, hub)


def left_out(cfg, org, repos):
    """The checkouts in the group folders of the org that the scan does not show."""
    work = docs_home.work_root(cfg)
    seen = {Path(os.path.realpath(r.top)) for r in repos}
    groups = [work / g for g, name in cfg.get("groups", {}).items() if name == org]
    return sum(1 for f in folders(cfg, org) if f.parent in groups and Path(os.path.realpath(f)) not in seen)


def run(cfg, org, with_remote=False, picks=()):
    repos, suggestions = scan(cfg, org, with_remote)
    return do(cfg, picks, suggestions) if picks else report(org, repos, suggestions, left_out(cfg, org, repos))
