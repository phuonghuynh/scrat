"""The docs home of a repo: the folder and the GitHub repo that hold its docs. Standard library only.

The order: 1. the [docs] row whose path is the checkout or inside it; 2. the docs/ folder of the checkout; 3. the docs
home of its org (`docs = "OWNER"` in [orgs.NAME]: the private repo OWNER/REPO-docs, cloned into docs/); 4. none.
`docs = "repo"`, the default, means docs/ of each code repo. An org "skip" has no docs home of its own.

find() reads files and local git only, so a hook can call it. get() is `scrat docs get [REPO]`: it prints the docs
folder, and clones it first with gh when it is not on this device. A GitHub owner in [accounts] uses its own gh login:
the token of that login goes to the one child process as GH_TOKEN. It is never printed or stored, and the active login
of the device does not change. An agent reads the checkout; gh is no file reader.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess

from . import repo_map

IN_REPO = "repo"
OWNER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?")
REPO = re.compile(rf"{OWNER.pattern}/[A-Za-z0-9_.-]+")


@dataclass(frozen=True)
class Home:
    path: Path              # the docs folder on this device
    repo: str | None        # OWNER/NAME on GitHub, None when it is not known
    source: str             # "row", "folder" or "org"

    @property
    def present(self):
        return self.path.is_dir()


def work_root(cfg):
    return Path(cfg.get("work_root") or Path.home()).expanduser()


def github_repo(folder):
    """OWNER/NAME of a checkout with a github.com remote, else None."""
    key = repo_map.remote_key(folder) or ""
    return key.removeprefix("github.com/") if key.startswith("github.com/") else None


def rows(cfg):
    """[(key, folder, OWNER/NAME or None)] of the [docs] table."""
    named = cfg.get("docs_repos", {})
    return [(key, work_root(cfg) / rel, named.get(key)) for key, rel in cfg.get("docs", {}).items()]


def org_owner(cfg, org):
    """The GitHub owner that holds the docs of an org, or None: docs/ of each code repo."""
    value = (cfg.get("orgs", {}).get(org) or {}).get("docs", IN_REPO) if org and org != "skip" else IN_REPO
    return value if isinstance(value, str) and value != IN_REPO and OWNER.fullmatch(value) else None


def main_checkout(top):
    """The main checkout of a git worktree; top itself when it is no worktree. A docs checkout is in the main one."""
    common = repo_map.git(top, "rev-parse", "--path-format=absolute", "--git-common-dir")
    main = Path(os.path.realpath(common)) if common else None
    return main.parent if main and main.name == ".git" else top


def find(cfg, project):
    """The Home of a project (repo_map.find_project), or None. A worktree uses the docs of its main checkout."""
    top = Path(os.path.realpath(project.top))
    main = main_checkout(top)
    for place in dict.fromkeys((top, main)):
        for _, folder, repo in rows(cfg):
            real = Path(os.path.realpath(folder))
            if real == place or real.is_relative_to(place):
                return Home(folder, repo or (github_repo(real) if real.is_dir() else None), "row")
        if (place / "docs").is_dir():
            return Home(place / "docs", github_repo(place / "docs"), "folder")
    owner = org_owner(cfg, project.org)
    return Home(main / "docs", f"{owner}/{project.name}-docs", "org") if owner else None


def start_line(cfg, project, command="scrat docs get"):
    """One line for the start hook: the docs are not on this device, or they are outside this folder (a worktree).
    "" when they are in the project folder, or when it has no docs home."""
    home = find(cfg, project)
    if home is None:
        return ""
    if not home.present and home.source == "org":                   # no network here: the repo may not exist yet
        return f"No docs of {project.name} on this device. When {home.repo} exists, get them: {command}"
    if not home.present:
        return f"The docs of {project.name} are not on this device. Get them: {command}"
    inside = Path(os.path.realpath(home.path)).is_relative_to(Path(os.path.realpath(project.top)))
    return "" if inside else f"The docs of {project.name}, for each of its worktrees: {home.path}"


def login_of(cfg, owner):
    """The gh login of a GitHub owner from [accounts], or None: the active login."""
    table = {str(k).lower(): v for k, v in (cfg.get("accounts") or {}).items()}
    return table.get(owner.lower())


def gh_env(cfg, owner, run=subprocess.run):
    """The environment of a gh or git child process for a GitHub owner; None: as it is (the active login)."""
    login = login_of(cfg, owner)
    if not login:
        return None
    out = run(["gh", "auth", "token", "--hostname", "github.com", "--user", login], capture_output=True, text=True)
    token = out.stdout.strip() if out.returncode == 0 else ""
    if not token:
        raise SystemExit(f"gh has no login {login} (the [accounts] row of {owner}). Run: gh auth login")
    return {**os.environ, "GH_TOKEN": token}


def named_home(cfg, name):
    """The Home of a [docs] key, OWNER/NAME or a short repo name. More than one match is refused."""
    want = name.lower().removeprefix("https://").removeprefix("github.com/").strip("/")
    short = want.rsplit("/", 1)[-1]
    found = []
    for key, folder, repo in rows(cfg):
        repo = repo or (github_repo(folder) if folder.is_dir() else None)
        names = {key.lower(), key.lower().removesuffix("-docs")}
        if repo:
            names |= {repo.lower(), repo.lower().removesuffix("-docs"), repo.lower().split("/")[-1]}
        if want in names:
            found.append(Home(folder, repo, "row"))
    if "/" not in want:                                             # a checkout in a group folder, by its folder name
        for group in cfg.get("groups", {}):
            top = work_root(cfg) / group / short
            if (top / ".git").exists() and (project := repo_map.find_project(top, cfg, {})):
                home = find(cfg, project)
                if home and all(Path(os.path.realpath(h.path)) != Path(os.path.realpath(home.path)) for h in found):
                    found.append(home)
    if len(found) > 1:
        raise SystemExit(f"{name} has more than one docs home: " + ", ".join(h.repo or str(h.path) for h in found)
                         + ". Give OWNER/NAME.")
    return found[0] if found else None


def hide_from_source(folder):
    """A docs checkout inside a code checkout stays out of its git status: a line in .git/info/exclude, which is
    local to the device. Returns True when it wrote the line."""
    top = repo_map.git(folder.parent, "rev-parse", "--show-toplevel")
    if not top or subprocess.run(["git", "-C", top, "check-ignore", "-q", str(folder)]).returncode == 0:
        return False
    file = Path(top, repo_map.git(top, "rev-parse", "--git-path", "info/exclude"))
    rel = Path(os.path.realpath(folder)).relative_to(Path(os.path.realpath(top))).as_posix()
    file.parent.mkdir(parents=True, exist_ok=True)
    text = file.read_text(encoding="utf-8") if file.is_file() else ""
    file.write_text(text + ("" if not text or text.endswith("\n") else "\n") + f"/{rel}/\n", encoding="utf-8")
    return True


def clone(cfg, home, run=subprocess.run):
    if not home.repo or not REPO.fullmatch(home.repo):
        raise SystemExit(f"{home.path} is not on this device, and its GitHub repo is not known. Give the [docs] row "
                         'a repo: { path = "...", repo = "OWNER/NAME" }')
    parent = home.path.parent
    if home.path.name == "docs" and not (parent / ".git").exists():
        raise SystemExit(f"{parent} is not a checkout. Clone the code repo first: a clone into it later would fail, "
                         "because the folder is not empty.")
    parent.mkdir(parents=True, exist_ok=True)
    out = run(["gh", "repo", "clone", home.repo, str(home.path)], capture_output=True, text=True,
              env=gh_env(cfg, home.repo.split("/")[0], run))
    if out.returncode != 0:
        raise SystemExit(f"gh could not clone {home.repo}. Check that the repo exists and that the login can see it "
                         "(the [accounts] table).")
    return hide_from_source(home.path)


def pull(cfg, home, run=subprocess.run):
    if not (home.path / ".git").exists():
        raise SystemExit(f"{home.path} is a part of its code repo: pull that repo.")
    env = gh_env(cfg, home.repo.split("/")[0], run) if home.repo else None
    out = run(["git", "-C", str(home.path), "pull", "--ff-only", "--quiet"], capture_output=True, text=True, env=env)
    if out.returncode != 0:
        raise SystemExit(f"git could not fast-forward {home.path}. Look at its git status; nothing was changed by "
                         "force.")


def get(cfg, name=None, update=False, run=subprocess.run):
    """The lines of `scrat docs get [REPO] [--pull]`: the docs folder is the first line."""
    if name:
        home = named_home(cfg, name)
    else:
        project = repo_map.find_project(Path.cwd(), cfg, {})
        if project is None:
            raise SystemExit("This folder is not in a git repo. Give a repo: scrat docs get REPO")
        name, home = project.name, find(cfg, project)
    if home is None:
        raise SystemExit(f'No docs home for {name}: no [docs] row, no docs/ folder, and its org has no docs = "OWNER".')
    if home.present:
        if update:
            pull(cfg, home, run)
        return [str(home.path)]
    hidden = clone(cfg, home, run)
    lines = [str(home.path), f"Cloned {home.repo}."]
    if hidden:
        lines.append("Its folder is in .git/info/exclude of the code repo (this device only).")
    if home.source == "org":
        root = Path(os.path.realpath(work_root(cfg)))
        real = Path(os.path.realpath(home.path))
        if real.is_relative_to(root):
            lines.append(f'To see its board in the reviews, add to [docs] in scrat.toml: "{home.repo.split("/")[1]}" = '
                         f'{{ path = "{real.relative_to(root).as_posix()}", repo = "{home.repo}" }}')
    return lines
