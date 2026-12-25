"""`scrat notes build [--apply]`: write the parts of the notes that need no judgment (owner request, 2026-12-22;
scrat-docs proposal 202612221228-notes-build, P2). Standard library only.

- A repo with a docs board and no index note gets one: the `scrat register` code, with the source README.md, the
  start page of its docs (index.md or README.md) and the docs pages that the start page links (tracked files only).
- Each index note of a repo with a board gets a block "Proposals", made again at each run from the board: a link to
  the board, then one line for each Live and Design row. The block has start and end markers, and the build never
  changes a line outside them.
- With no --apply, it shows the changes and writes nothing. With --apply, it writes them, then indexes the notes.
- The weekly quality run has a step "notes" that runs the build with --apply (D12): on the device of the owner's
  weekly run only, so two devices do not change one index note.
- An org with `notes = false`, the org `skip`, and a board whose docs repo has no GitHub remote are left out.
"""
from dataclasses import dataclass
from pathlib import Path
import re
from urllib.parse import quote

from . import notes_scan
from . import register
from . import repo_map

START = "<!-- scrat notes build: proposals, start -->"
END = "<!-- scrat notes build: proposals, end -->"
BLOCK = re.compile(re.escape(START) + r".*?" + re.escape(END) + r"\n?", re.S)
STATUS_LIMIT = 120
MD_LINK = re.compile(r"\]\(([^)\s#]+\.md)(?:#[^)]*)?\)")


@dataclass
class Change:
    path: Path          # the index note
    kind: str           # new, update or same
    text: str           # the whole new text of the note
    rows: int           # the board rows in the block
    docs: int = 0       # the docs links of a new note


def clip(text, limit=STATUS_LIMIT):
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def docs_id(path):
    """(host/owner/repo of the git repo of a path, the git top of it), or (None, None) with no GitHub remote."""
    top = repo_map.git(path, "rev-parse", "--show-toplevel")
    if not top:
        return None, None
    try:
        return register.identity(Path(top)), Path(top).resolve()
    except SystemExit:
        return None, None


def blob_url(path, repo=None):
    """The GitHub link of a file in a git repo, or None. repo: (key, top) of docs_id, to skip the git call."""
    key, top = repo or docs_id(path.parent)
    target = path.resolve()
    if not key or not target.is_relative_to(top):
        return None
    return f"https://{key}/blob/HEAD/{quote(target.relative_to(top).as_posix())}"


def tracked(path):
    return bool(repo_map.git(path.parent, "ls-files", "--", path.name))


def block(board):
    """The text of the Proposals block of a board."""
    repo = docs_id(board.path.parent)
    lines = [START, "## Proposals", "",
             f"Board: {blob_url(board.path, repo)} (made by `scrat notes build` from the board; edits in this block "
             "are lost).", ""]
    for row in board.rows:
        url = blob_url(board.path.parent / row.href, repo) if row.href and "://" not in row.href else None
        title = f"[{row.title}]({url})" if url else row.title
        lines.append(f"- {row.section}: {title}" + (f": {clip(row.status)}" if row.status else "") + ".")
    if not board.rows:
        lines.append("- No open proposals on the board.")
    return "\n".join(lines + [END]) + "\n"


def with_block(text, new_block):
    """The note with the block in place of the old one, or added at the end."""
    if BLOCK.search(text):
        return BLOCK.sub(lambda _: new_block, text, count=1)
    return text.rstrip("\n") + "\n\n" + new_block


def start_docs(board):
    """The docs of a new index note, relative to the source checkout: the source README.md, the docs start page and
    the tracked pages that it links, inside the docs folder."""
    top, folder = board.top, board.folder.resolve()
    out = [top / "README.md"] if (top / "README.md").is_file() and tracked(top / "README.md") else []
    start = next((folder / n for n in ("index.md", "README.md") if (folder / n).is_file()), None)
    if start:
        out.append(start)
        for href in MD_LINK.findall(start.read_text(encoding="utf-8")):
            if "://" in href:
                continue
            page = (start.parent / href).resolve()
            if page.is_relative_to(folder) and page.is_file() and tracked(page):
                out.append(page)
    seen = []
    for page in out:
        rel = page.resolve().relative_to(top.resolve()).as_posix()
        if rel not in seen:
            seen.append(rel)
    return seen


def plan(cfg, home, found_boards, org=None):
    """[Change] for each board of a repo: its index note, new or with the block made again."""
    knowledge = Path(home) / "knowledge"
    out = []
    for board in found_boards:
        if (not notes_scan.is_repo(board.key) or notes_scan.stays_out(cfg, board.org) or board.top is None
                or board.path is None or org not in (None, board.org) or not blob_url(board.path)):
            continue
        new_block = block(board)
        note = knowledge / "repos" / board.key / "index.md"
        if note.is_file():
            old = note.read_text(encoding="utf-8")
            text = with_block(old, new_block)
            out.append(Change(note, "same" if text == old else "update", text, len(board.rows)))
            continue
        if (Path(home) / "archive" / "repos" / board.key / "index.md").is_file():
            continue                    # the owner retired this index note (notes_archive.py)
        docs = start_docs(board)
        files = register.plan(home, repo=board.top, docs=docs)
        path, data = next((p, d) for p, d in files.items() if Path(p).name == "index.md")
        if Path(path).resolve() != note.resolve():
            continue                    # the remote of the checkout names another repo than the board
        out.append(Change(note, "new", with_block(data.decode(), new_block), len(board.rows), len(docs)))
    return out


def report(home, changes, apply):
    verb = "Wrote" if apply else "Preview"
    lines = []
    for change in changes:
        if change.kind == "same":
            continue
        rel = change.path.relative_to(home).as_posix()
        what = (f"a new index note, {change.docs} docs links, {change.rows} board rows" if change.kind == "new"
                else f"the Proposals block, {change.rows} board rows")
        lines.append(f"- {verb}: {rel}: {what}")
    same = sum(c.kind == "same" for c in changes)
    head = (f"Notes build: {sum(c.kind == 'new' for c in changes)} new index notes, "
            f"{sum(c.kind == 'update' for c in changes)} updates, {same} with no change.")
    tail = [] if apply or len(lines) == 0 else ["", "Run `scrat notes build --apply` to write them."]
    return "\n".join([head, *lines, *tail])


def build(cfg, home, apply=False, org=None, index=None):
    """([Change], the report text). With apply, write the changes, then index the notes."""
    changes = plan(cfg, home, notes_scan.boards(cfg), org)
    if apply:
        knowledge = (Path(home) / "knowledge" / "repos").resolve()
        for change in changes:
            if change.kind == "same":
                continue
            if not change.path.resolve().is_relative_to(knowledge):
                raise SystemExit(f"Unsafe destination: {change.path}")
            change.path.parent.mkdir(parents=True, exist_ok=True)
            change.path.write_text(change.text, encoding="utf-8")
        if any(c.kind != "same" for c in changes):
            if index is None:
                from . import memory
                index = memory.index
            index(home, cfg)
    return changes, report(home, changes, apply)


def run(cfg, home, apply=False, org=None, index=None):
    """`scrat notes build`: the report text."""
    return build(cfg, home, apply, org, index)[1]


def weekly_step(cfg, home, dry_run=False, index=None):
    """The step "notes" of `scrat quality weekly` (D12): the build with --apply; a preview in a dry run."""
    changes, text = build(cfg, home, apply=not dry_run, index=index)
    return text, {"notes_changed": sum(c.kind != "same" for c in changes)}
