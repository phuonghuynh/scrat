"""`scrat init FOLDER [--repo OWNER/NAME]`: make a new notes repo.

It writes scrat.toml, scrat.local.toml (git-ignored), .gitignore, an empty knowledge/ folder and the agent files
that come with scrat (agents/: the skills scrat-docs, scrat-fix-notes and scrat-worklog, yours to change), then makes the
first commit on the branch main. With --repo it makes a private GitHub repo with gh and pushes, and the rule
"github.com/OWNER" = "personal" in [remotes]: the repos of that owner get the tasks and the finish check. It refuses a
folder that is not empty, and a GitHub repo that exists already: clone that one instead.
"""
from pathlib import Path
import shutil
import subprocess

from . import __version__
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


def init(folder, repo=None, run=subprocess.run, which=shutil.which):
    folder = Path(folder).expanduser().resolve()
    if folder.exists() and any(folder.iterdir()):
        raise SystemExit(f"{folder} is not empty. Give a new folder, or run `scrat install` in a notes repo.")
    if repo:
        if not which("gh"):
            raise SystemExit("Install the GitHub CLI (gh) and log in, or run without --repo.")
        if run(["gh", "repo", "view", repo], capture_output=True, text=True).returncode == 0:
            raise SystemExit(f"{repo} exists. Clone it (gh repo clone {repo} {folder}), then run `scrat install`.")
    (folder / "knowledge").mkdir(parents=True)
    (folder / "knowledge" / ".gitkeep").write_text("", encoding="utf-8")
    (folder / "scrat.toml").write_text(shared_text(repo), encoding="utf-8")
    (folder / "scrat.local.toml").write_text(local_text(folder), encoding="utf-8")
    (folder / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    shutil.copytree(AGENTS, folder / "agents", ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
    lines = [f"New notes repo: {folder}"]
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
        view = run(["gh", "repo", "view", repo, "--json", "isPrivate", "-q", ".isPrivate"], capture_output=True,
                   text=True)
        if view.stdout.strip() != "true":
            raise SystemExit(f"{repo} is not private. Make it private now: gh repo edit {repo} --visibility private "
                             "--accept-visibility-change-consequences")
        lines.append(f"Private GitHub repo: {repo}")
    lines.append(f'Next: scrat --home "{folder.as_posix()}" memory up --client claude')
    return lines
