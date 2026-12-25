"""`scrat publish`: commit and push the notes and the logs of the notes repo. Standard library only.

It stages only these files: the notes (knowledge/**/*.md), the retired notes (archive/**/*.md), the logs (logs/**/*.jsonl) and the search test results
(eval/results.md). It refuses:
- an origin that is not the private GitHub repo that `gh repo view` reports (the notes never go to a public repo);
- a branch that is not in step with its upstream (pull or push first, by hand).
--dry-run lists the files and changes nothing. The agent runs it only with the owner's approval: it pushes.
"""
import json
import subprocess

MESSAGE = "Sync the notes and the logs"
SPECS = (":(glob)knowledge/**/*.md", ":(glob)logs/**/*.jsonl", ":(glob)archive/**/*.md", "eval/results.md")


def git(home, *args, run=subprocess.run, **kwargs):
    return run(["git", "-C", str(home), *args], capture_output=True, text=True, **kwargs)


def check_origin(home, run=subprocess.run):
    """SystemExit unless the push URL of origin is the private GitHub repo of the notes repo."""
    origin = git(home, "remote", "get-url", "--push", "origin", run=run).stdout.strip().removesuffix(".git")
    if not origin:
        raise SystemExit("This home has no GitHub repo (no origin), so there is nothing to publish to. To make its "
                         "private repo: gh repo create LOGIN/.scrat --private --source HOME --remote origin --push.")
    view = run(["gh", "repo", "view", "--json", "url,isPrivate"], cwd=str(home), capture_output=True, text=True)
    try:
        repo = json.loads(view.stdout or "{}")
    except ValueError:
        repo = {}
    url = str(repo.get("url") or "").removesuffix(".git")
    ssh = url.replace("https://github.com/", "git@github.com:")
    if view.returncode != 0 or not url or origin not in (url, ssh):
        raise SystemExit("Refused: origin is not the GitHub repo that gh reports. Check `git remote -v` and gh auth.")
    if repo.get("isPrivate") is not True:
        raise SystemExit(f"Refused: {url} is not private. The notes repo must be private.")
    return url


def check_upstream(home, run=subprocess.run):
    """SystemExit unless the branch has an upstream and is in step with it (after a fetch)."""
    if git(home, "fetch", "origin", run=run).returncode != 0:
        raise SystemExit("git fetch origin failed: check the network and the login.")
    counts = git(home, "rev-list", "--left-right", "--count", "HEAD...@{u}", run=run)
    if counts.returncode != 0:
        raise SystemExit("The branch has no upstream: set it with git push -u origin HEAD, by hand.")
    if counts.stdout.split() != ["0", "0"]:
        ahead, behind = (counts.stdout.split() + ["?", "?"])[:2]
        raise SystemExit(f"The branch is {ahead} ahead and {behind} behind its upstream: pull or push by hand first.")


def changed(home, run=subprocess.run):
    """The changed and new files of SPECS, relative to the notes repo (git status -z: no quoting)."""
    out = git(home, "status", "--porcelain", "-z", "--untracked-files=all", "--", *SPECS, run=run).stdout
    names, items = [], out.split("\0")
    skip = False
    for item in items:
        if skip or len(item) < 4:
            skip = False
            continue
        names.append(item[3:])
        skip = item[0] in "RC"                             # a rename or copy: the next item is the old path
    return names


def run(home, dry_run=False, runner=subprocess.run):
    """The report lines. Pushes one commit when a file changed."""
    url = check_origin(home, runner)
    check_upstream(home, runner)
    names = changed(home, runner)
    if not names:
        return [f"Nothing to publish: the notes and the logs are in step with {url}."]
    lines = [f"{'Would publish' if dry_run else 'Publish'} {len(names)} files to {url}:"]
    lines += [f"  {name}" for name in names[:20]] + ([f"  ... {len(names) - 20} more"] if len(names) > 20 else [])
    if dry_run:
        return lines + ["Dry run: no commit, no push."]
    git(home, "add", "--", *names, run=runner, check=True)
    git(home, "commit", "-q", "--only", "-m", MESSAGE, "--", *names, run=runner, check=True)
    git(home, "push", "-q", "origin", "HEAD", run=runner, check=True)
    return lines + ["Committed and pushed."]
