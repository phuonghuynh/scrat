"""The owner's picks of the monthly design review: `scrat tasks daily --extend | --remove | --hold` (proposal
202612230946-worklog-monthly-design-review, D2 to D6). Standard library only.

- extend REPO#N: the hold of a design starts again, today plus 3 months (a `[scrat] Keep until` comment).
- remove REPO#N: the design is not on hold any more. A comment, the issue closes as not planned, the label leaves.
- hold REPO/PROPOSAL: an issue with the label on-hold and the git ref of the files, then the proposal and its board
  row leave the docs checkout. The owner approves the commit of the docs repo after that.
Each action checks all its items first. Without apply it prints the plan and changes nothing. A hold needs files that
are on GitHub with no other change, so git can always give them back.
"""
from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
import re
import shutil
import subprocess

from . import designs
from . import monthly
from . import repo_map
from . import todos
from .worklog import GhError, MARKER

COLOR = "BFD4F2"
GOAL_MAX = 1500
LINKS_SHOWN = 20
HEADING = re.compile(r"^## ")


@dataclass
class Hold:
    """One design that goes on hold, after all checks passed."""
    repo: str            # OWNER/NAME of the docs repo on GitHub
    name: str            # the [docs] key
    board: Path
    row: str             # the board row, as it is in the file
    title: str
    written: date
    path: Path           # the folder or the file of the proposal
    rel: str             # its path in the docs repo
    sha: str
    body: str
    number: int | None   # an open on-hold issue of the same proposal, from an earlier run that stopped


def git(folder, *args):
    out = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise GhError(f"git {args[0]} in {folder}: {(out.stderr or out.stdout).strip()}")
    return out.stdout


def docs_name(cfg, org, repo):
    """The [docs] key of a short repo name (app or app-docs) of the org."""
    names = monthly.docs_of(cfg, org)
    name = next((n for n in (repo, f"{repo}-docs") if n in names), None)
    if name is None:
        raise GhError(f"{repo} is not a docs repo of the org {org}")
    return name


def on_hold_issue(cfg, org, owner, ref, gh):
    """(docs name, OWNER/NAME, issue) of REPO#N. An issue that is not an open on-hold issue is refused."""
    match = re.fullmatch(r"([\w.-]+)#(\d+)", ref)
    if not match:
        raise GhError(f"Give REPO#N, such as app#12, not '{ref}'")
    name = docs_name(cfg, org, match.group(1))
    repo, number = repo_map.docs_repo(cfg, name, owner), match.group(2)
    issue = json.loads(gh(["issue", "view", number, "-R", repo, "--json", "number,title,state,labels,comments"]))
    labels = {label.get("name") for label in issue.get("labels") or []}
    if monthly.LABEL not in labels:
        raise GhError(f"{name}#{number} has no label {monthly.LABEL}")
    return name, repo, issue


def comment_once(gh, repo, issue, body):
    """Post a comment, unless it is the last one already (a run that stopped and starts again)."""
    comments = issue.get("comments") or []
    if not comments or (comments[-1].get("body") or "").strip() != body:
        gh(["issue", "comment", str(issue["number"]), "-R", repo, "--body", body])


def update_state(name, number, until=None):
    """Set the new hold end of an issue in the state file, or drop the issue."""
    out = []
    for item in todos.load(monthly.NAME):
        if item.get("repo") == name and item.get("number") == number:
            if until is None:
                continue
            item = {**item, "until": until}
        out.append(item)
    todos.save(out, monthly.NAME)


def extend(cfg, org, owner, refs, today, apply, gh):
    """Yield the lines of the plan or of the result."""
    found = [on_hold_issue(cfg, org, owner, ref, gh) for ref in dict.fromkeys(refs)]
    for name, _, issue in found:
        if issue["state"] != "OPEN":
            raise GhError(f"{name}#{issue['number']} is closed")
    until = designs.add_months(today, designs.HOLD_MONTHS).isoformat()
    for name, repo, issue in found:
        if apply:
            comment_once(gh, repo, issue, f"{MARKER} Keep until {until}")
            update_state(name, issue["number"], until)
        yield f"{'Extended' if apply else 'Plan: extend'} {name}#{issue['number']} to {until}: {issue['title']}"


def remove(cfg, org, owner, refs, today, apply, gh):
    """Yield the lines of the plan or of the result. The label leaves last, so a run that stopped can run again."""
    found = [on_hold_issue(cfg, org, owner, ref, gh) for ref in dict.fromkeys(refs)]
    for name, repo, issue in found:
        number = str(issue["number"])
        if apply:
            if issue["state"] == "OPEN":
                comment_once(gh, repo, issue, f"{MARKER} Removed on {today.isoformat()}: the design is not on hold any "
                                              "more. Git keeps its files.")
                gh(["issue", "close", number, "-R", repo, "--reason", "not planned"])
            gh(["issue", "edit", number, "-R", repo, "--remove-label", monthly.LABEL])
            update_state(name, issue["number"])
        yield f"{'Removed' if apply else 'Plan: remove'} {name}#{number}: {issue['title']}"


def goal_text(text):
    """The Goal section of a proposal with its lines, or its first prose; links become their text."""
    lines = text.splitlines()
    start = next((n + 1 for n, line in enumerate(lines) if monthly.GOAL.match(line)), None)
    if start is None:
        return monthly.about(text)
    end = next((n for n in range(start, len(lines)) if HEADING.match(lines[n])), len(lines))
    goal = designs.LINK.sub(lambda m: m.group(1), "\n".join(lines[start:end])).strip()
    return goal if len(goal) <= GOAL_MAX else goal[:GOAL_MAX].rsplit("\n", 1)[0].rstrip() + "\n…"


def board_row(board, wanted):
    """(row, title, written, target path, {column: cell}) of a proposal of "Designs, not built"."""
    section = designs.SECTION.search(board.read_text(encoding="utf-8"))
    rows = [line for line in section.group(1).splitlines() if line.lstrip().startswith("|")] if section else []
    header = [cell.lower() for cell in designs.cells(rows[0])] if rows else []
    found = []
    for row in rows[1:]:
        parts = designs.cells(row)
        link = designs.LINK.search(parts[0]) if parts else None
        if not link:
            continue
        first = link.group(2).removeprefix("./").split("#")[0].split("/")[0]
        written = designs.to_date(designs.FOLDER_DATE.match(first))
        if written and first.removesuffix(".md") == wanted.removesuffix(".md"):
            found.append((row, link.group(1), written, board.parent / first, dict(zip(header, parts))))
    if len(found) != 1:
        raise GhError(f"{board}: {len(found)} rows of \"Designs, not built\" link to {wanted}")
    return found[0]


def pushed_sha(path, folder):
    """The commit on GitHub that holds the proposal just as it is on this device. Refuses each other state."""
    git(folder, "fetch", "--quiet")
    sha = git(folder, "rev-parse", "@{upstream}").strip()
    if git(folder, "rev-list", "--count", "HEAD..@{upstream}").strip() != "0":
        raise GhError(f"{folder} is behind GitHub: pull first")
    if git(folder, "diff", "--name-only", sha, "--", str(path)).strip():
        raise GhError(f"{path} has changes that are not on GitHub: commit and push them first")
    extra = [line[3:] for line in git(folder, "status", "--porcelain", "--ignored", "--untracked-files=all", "--",
                                      str(path)).splitlines() if not line.rstrip('"').endswith(".DS_Store")]
    if extra:
        raise GhError(f"{path} has files that git does not hold: {', '.join(extra[:3])}")
    return sha


def check_hold(cfg, org, owner, ref, today, gh):
    repo, _, wanted = ref.partition("/")
    wanted = wanted.strip("/")
    if not wanted or "/" in wanted or wanted.startswith("."):
        raise GhError(f"Give REPO/PROPOSAL, such as app/202611091459-name, not '{ref}'")
    name = docs_name(cfg, org, repo)
    work = Path(cfg.get("work_root") or Path.home()).expanduser().resolve()
    board = designs.board_path((work / cfg["docs"][name]).resolve())
    if board is None:
        raise GhError(f"{name}: no board on this device")
    row, title, written, path, cells = board_row(board, wanted)
    if not path.exists() or path.is_symlink():
        raise GhError(f"{path} is not a folder or a file")
    top = Path(git(board.parent, "rev-parse", "--show-toplevel").strip()).resolve()
    sha, rel = pushed_sha(path, top), path.resolve().relative_to(top).as_posix()
    repo = repo_map.docs_repo(cfg, name, owner)
    kind = "tree" if path.is_dir() else "blob"
    main = path / "proposal.md" if path.is_dir() else path
    goal = goal_text(main.read_text(encoding="utf-8")) if main.is_file() else ""
    body = "\n".join([
        f"**On hold since {today.isoformat()}.** The owner put this design on hold in the monthly design review.", "",
        f"- Written: {written.isoformat()}",
        f"- Board status: {cells.get('status') or 'none'}",
        f"- Board, open items: {cells.get('open') or 'none'}",
        f"- The proposal at its last commit: https://github.com/{repo}/{kind}/{sha}/{rel}", "",
        "## Goal (from the proposal)", "", goal or "The proposal has no goal text.", "", "## After 3 months", "",
        "The monthly design review asks the owner to extend the hold or to remove it.",
        f"To start the work again, restore the files in the docs repo with `git checkout {sha[:10]} -- {rel}`, then add "
        "a row to the board.", ""])
    listed = json.loads(gh(["issue", "list", "-R", repo, "--label", monthly.LABEL, "--state", "open", "--limit", "300",
                            "--json", "number,body"]) or "[]")
    same = re.compile(rf"/(?:tree|blob)/[0-9a-f]{{7,40}}/{re.escape(rel)}(?![\w.-])")
    number = next((i["number"] for i in listed if same.search(i.get("body") or "")), None)
    return Hold(repo, name, board, row, " ".join(title.split()), written, path, rel, sha, body, number)


def links_to(cfg, hold):
    """"file:line" of each Markdown line of the docs checkouts that names the proposal, its own files left out."""
    work, out = Path(cfg.get("work_root") or Path.home()).expanduser().resolve(), []
    needle = hold.path.name.removesuffix(".md")
    for _, folder, _ in designs.boards(cfg, work):
        for file in sorted(folder.rglob("*.md")) if folder.is_dir() else []:
            if file == hold.path or hold.path in file.parents:
                continue
            try:
                lines = file.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError):
                continue
            out += [f"{file}:{n}" for n, line in enumerate(lines, 1) if needle in line and line != hold.row]
    return out


def make_issue(hold, gh):
    labels = json.loads(gh(["label", "list", "-R", hold.repo, "--search", monthly.LABEL, "--json", "name"]) or "[]")
    if monthly.LABEL not in {label.get("name") for label in labels}:
        gh(["label", "create", monthly.LABEL, "-R", hold.repo, "--color", COLOR])
    url = gh(["issue", "create", "-R", hold.repo, "--title", f"[{hold.body[16:20]}] {hold.title}", "--label",
              monthly.LABEL, "--body", hold.body]).strip()
    return int(url.rsplit("/", 1)[-1])


def drop_files(hold):
    """Take the row out of the board, then delete the proposal. The board may have other local edits: they stay."""
    data = hold.board.read_bytes().decode("utf-8")
    kept = [line for line in data.splitlines(keepends=True) if line.rstrip("\r\n") != hold.row]
    hold.board.write_bytes("".join(kept).encode("utf-8"))
    shutil.rmtree(hold.path) if hold.path.is_dir() else hold.path.unlink()


def hold(cfg, org, owner, refs, today, apply, gh):
    """Yield the lines of the plan or of the result."""
    checked = [check_hold(cfg, org, owner, ref, today, gh) for ref in dict.fromkeys(refs)]
    for item in checked:
        links = links_to(cfg, item)
        issue = f"{item.name}#{item.number}" if item.number else "a new issue"
        if apply:
            if item.number is None:
                item.number = make_issue(item, gh)
            issue = f"{item.name}#{item.number}"
            drop_files(item)
            fresh = monthly.parse_hold({"number": item.number, "title": item.title, "body": item.body,
                                        "createdAt": today.isoformat(),
                                        "url": f"https://github.com/{item.repo}/issues/{item.number}"},
                                       item.name, org, set())
            update_state(item.name, item.number)
            todos.save(todos.load(monthly.NAME) + [fresh], monthly.NAME)
        yield (f"{'On hold' if apply else 'Plan: hold'} {item.name}/{item.path.name}: {issue}, git ref {item.sha[:10]}; "
               f"{item.path} and its board row {'left' if apply else 'leave'} the checkout.")
        if links:
            yield f"  {len(links)} lines name it. Point them at the issue, then run scrat check-links:"
            yield from (f"  - {link}" for link in links[:LINKS_SHOWN])
            if len(links) > LINKS_SHOWN:
                yield f"  - and {len(links) - LINKS_SHOWN} more"
    if apply:
        yield "The docs changes are not committed: the owner approves the commit."


ACTIONS = {"extend": extend, "remove": remove, "hold": hold}


def run(kind, cfg, org, owner, refs, today, apply, gh):
    yield from ACTIONS[kind](cfg, org, owner, refs, today, apply, gh)
    if not apply:
        yield "Nothing changed. Add --apply to do it."
