"""`scrat init [FOLDER] [--yes | --no-repo]`: make the home of scrat on this device (default ~/.scrat).

The trust source is the active gh login (`gh api user`). The home has one private GitHub repo with a fixed name:
<login>/.scrat.
- <login>/.scrat exists (a second device): "Clone your scrat repo ...? [Y/n]". Yes clones it into FOLDER; a public
  repo is refused.
- Else: "Create a new private repo to hold the scrat config? The name is .scrat and cannot change. [Y/n]". Yes writes
  scrat.toml, scrat.local.toml (git-ignored), .gitignore, an empty knowledge/ folder and the agent files that come with
  scrat (agents/: the skills scrat-docs, scrat-fix-notes and scrat-worklog, yours to change), makes the first commit
  on main, makes the private repo with gh and pushes. The rule "github.com/LOGIN" = "personal" goes into [remotes].
- No, or no gh login: the same files, a local home only. With a gh login, [remotes] still gets the owner rule.
Enter means yes. With no terminal (an agent), --yes or --no-repo gives the answer: the agent asks the user first.
It refuses a folder that is not empty.
"""
from pathlib import Path
import shutil
import subprocess
import sys

from . import __version__
from . import repo_map
from .install import local_text

SHARED = """# scrat config, in git: the same on every device. The folders of one device go to scrat.local.toml.

[orgs.personal]
calendar = "knowledge/tasks/personal"   # the task calendar of this org

[remotes]                               # "host/owner" or "host" = an org key, or "skip" for no task trace
{owner_rule}# "github.com/your-company" = "work"

[memory]
compose_project = "scrat-memory"        # the Docker Compose project of the search stack

[judge]
channel = "off"                         # off, claude-api or claude-cli: off sends no note text to a model

[trace]
# credential = "NAME"                   # the scrat creds name of the Langfuse keys (scrat trace up)

[kit]
version = "v{kit_version}"                      # the scrat version of each device: the daily sync installs it
# extras = ["quality"]                  # the judge channel claude-api needs the Anthropic SDK
"""
GITIGNORE = "scrat.local.toml\ntasks.local/\n.ignoreme/\n"
AGENTS = Path(__file__).resolve().parent / "agents"         # the agent files that come with scrat


def shared_text(repo=None):
    """scrat.toml of a new notes repo. A remote key is lower case (repo_map.remote_key)."""
    owner = repo.split("/")[0].lower() if repo else ""
    return SHARED.format(owner_rule=f'"github.com/{owner}" = "personal"\n' if owner else "", kit_version=__version__)


REPO_NAME = ".scrat"                      # the fixed name of the private repo of the home (owner, 2026-12-19)
CREATE = "Create a new private repo to hold the scrat config? The name is .scrat and cannot change."


def gh_login(run=subprocess.run, which=shutil.which):
    """The active gh login, the trust source of the repo; None with no gh or no login."""
    if not which("gh"):
        return None
    out = run(["gh", "api", "user", "-q", ".login"], capture_output=True, text=True)
    return (out.stdout.strip() or None) if out.returncode == 0 else None


def repo_private(repo, run=subprocess.run):
    """None when the repo does not exist, else True (private) or False (public)."""
    out = run(["gh", "repo", "view", repo, "--json", "isPrivate", "-q", ".isPrivate"], capture_output=True, text=True)
    return None if out.returncode != 0 else out.stdout.strip() == "true"


def confirm(question, answer, ask=input, interactive=None):
    """The answer: --yes (True) or --no-repo (False), else the question in a terminal, where Enter means yes."""
    if answer is not None:
        return answer
    if not (sys.stdin.isatty() if interactive is None else interactive):
        raise SystemExit(f"{question}\nThis needs an answer. With no terminal, ask the user, then run "
                         "`scrat init --yes` (yes) or `scrat init --no-repo` (a local home only).")
    return ask(f"{question} [Y/n] ").strip().lower() in ("", "y", "yes")


def next_line(folder):
    home = "" if folder == repo_map.default_home().resolve() else f' --home "{folder.as_posix()}"'
    return (f"Next: scrat{home} org list (your orgs), scrat{home} install (a preview), then scrat{home} memory up "
            "--client claude")


def init(folder=None, answer=None, run=subprocess.run, which=shutil.which, ask=input, interactive=None):
    """The report lines. answer: True (--yes), False (--no-repo) or None (ask)."""
    folder = Path(folder or repo_map.default_home()).expanduser().resolve()
    if folder.exists() and any(folder.iterdir()):
        raise SystemExit(f"{folder} is not empty. Give a new folder, or run `scrat install` in a notes repo.")
    login = gh_login(run, which)                    # also for a local home: the rule of the owner's own repos
    repo, lines = (f"{login}/{REPO_NAME}" if login and answer is not False else None), []
    if repo:
        private = repo_private(repo, run)
        if private is False:
            raise SystemExit(f"{repo} is public. Make it private first: gh repo edit {repo} --visibility private "
                             "--accept-visibility-change-consequences")
        if private and confirm(f"Clone your scrat repo {repo} into {folder}?", answer, ask, interactive):
            run(["gh", "repo", "clone", repo, str(folder)], check=True)
            return [f"Cloned {repo} into {folder}.", next_line(folder)]
        if private or not confirm(CREATE, answer, ask, interactive):
            repo = None
    elif answer is not False:
        lines.append(f"No gh login: a local home only. Later: gh auth login, then gh repo create LOGIN/{REPO_NAME} "
                     f"--private --source {folder} --push.")
    (folder / "knowledge").mkdir(parents=True)
    (folder / "knowledge" / ".gitkeep").write_text("", encoding="utf-8")
    (folder / "scrat.toml").write_text(shared_text(f"{login}/{REPO_NAME}" if login else None), encoding="utf-8")
    (folder / "scrat.local.toml").write_text(local_text(folder), encoding="utf-8")
    (folder / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    shutil.copytree(AGENTS, folder / "agents", ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
    lines.insert(0, f"New scrat home: {folder}")
    git = ["git", "-C", str(folder)]
    run([*git, "init", "-q", "-b", "main"], check=True)
    run([*git, "add", "-A"], check=True)
    if run([*git, "commit", "-q", "-m", "scrat init"], capture_output=True, text=True).returncode != 0:
        lines.append("No commit: set your git name and email (git config --global user.name/user.email), then "
                     "commit by hand.")
        return lines
    if repo:
        run(["gh", "repo", "create", repo, "--private", "--source", str(folder), "--remote", "origin", "--push"],
            check=True)
        if repo_private(repo, run) is not True:
            raise SystemExit(f"{repo} is not private. Make it private now: gh repo edit {repo} --visibility private "
                             "--accept-visibility-change-consequences")
        lines.append(f"Private GitHub repo: {repo}")
    lines.append(next_line(folder))
    return lines
