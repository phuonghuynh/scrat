"""`scrat notes scan`: what the notes do not know yet (owner request, 2026-12-22; scrat-docs proposal
202612221228-notes-build, P1). Read only. Standard library only.

Sources:
- the proposal boards of the [docs] table: the rows of "Live, with open checks" and "Designs, not built";
- the built-in Claude Code memory: CLAUDE_CONFIG_DIR (else ~/.claude), projects/FOLDER/memory/*.md;
- the repo index notes (knowledge/repos/KEY/index.md) and the import log (logs/notes/DEVICE/YYYY-MM.jsonl, D11).
It reads files, and asks local git for the repo of a folder. No network, no model.

- The folder of a built-in memory folder: each known folder (the home, work_root and two levels under it, [repos])
  in the folder-name form of Claude Code, compared with the name. A folder with no match is unmatched.
- The state of a topic file: new (no import log row), changed (its blob hash differs from the last row) or imported.
- The pattern scan gives the kind and the file of each hit, never the value (record security/0001).
- The owner of a folder: an org folder of [groups], else its git repo, else the org of its group (a folder that is
  not a repo goes to the org, D5).
- The memory of an org with `notes = false` in its [orgs] table (another employer, D7), or of the org "skip", stays
  on the device: the scan gives its count only, and never reads it. So does a folder that `[notes] skip` names (a
  path under work_root, in the local config of the device): the owner left it out (P5, 2026-12-22).
- An unmatched folder shows under "Not imported" only while it has a new or changed file.
"""
from dataclasses import dataclass, field
from datetime import date
import json
from pathlib import Path
import re

from . import designs
from . import reads
from . import repo_map

SECTIONS = {"Live": re.compile(r"^## Live, with open checks[ \t]*\n(.*?)(?=^## |\Z)", re.S | re.M),
            "Design": designs.SECTION}
PATTERNS = {"private key": re.compile(r"BEGIN [A-Z ]*PRIVATE KEY"),
            "AWS key ID": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
            "token": re.compile(r"\b(?:ghp_|gho_|ghs_|github_pat_|xox[abpr]-|sk-[A-Za-z0-9_-]{20,})"),
            "password line": re.compile(r"(?i)\b(?:password|passwd|pwd)\s*[:=]\s*\S{4,}")}
INDEX = "MEMORY.md"
LOG_DIR = Path("logs") / "notes"


@dataclass
class Proposal:
    section: str        # Live or Design
    title: str
    folder: str         # the proposal folder (or file) name, such as 202612221228-notes-build
    href: str = ""      # the link of the row, relative to the board
    status: str = ""    # Live: "live since DATE, review on DATE"; Design: the Status cell


@dataclass
class Board:
    docs: str           # the key of the [docs] table
    key: str | None     # the source repo: host/owner/repo
    repo: str
    org: str | None
    rows: list[Proposal]
    top: Path | None = None     # the source checkout
    folder: Path | None = None  # the docs folder
    path: Path | None = None    # the board file


@dataclass
class TopicFile:
    name: str
    version: str
    state: str          # new, changed or imported
    hits: list[str]


@dataclass
class MemoryFolder:
    folder: str                 # the folder name under projects/
    path: Path | None           # the folder of the sessions, None when no known folder matches
    key: str | None             # host/owner/repo, org/ORG for an org folder, None
    repo: str
    org: str | None
    files: list[TopicFile] = field(default_factory=list)
    count: int = 0              # the topic files (also for a skipped folder, which is not read)
    skipped: bool = False       # named by `[notes] skip`: the owner left it out


def folder_form(path):
    """The name of the built-in memory folder of a session folder: each character that is not a letter or a digit
    becomes "-" (/Users/me/work/app is -Users-me-work-app)."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def subfolders(folder):
    try:
        return [p for p in folder.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != "Library"]
    except OSError:
        return []


def known_folders(cfg, user_home=None):
    """{folder-name form: path} of the folders where sessions start: the home and its folders, work_root, two levels
    under it, and each path of [repos]. One listing of each folder."""
    user_home = Path(user_home or Path.home())
    work = Path(cfg.get("work_root", user_home)).expanduser()
    paths = [user_home, *subfolders(user_home), work]
    for group in subfolders(work):
        paths += [group, *subfolders(group)]
    paths += [work / rel for rel in cfg.get("repos", {})]
    out = {}
    for path in paths:
        out.setdefault(folder_form(path), path)
        out.setdefault(folder_form(path.resolve()), path)
    return out


def plain(cell):
    """A board cell as one line of text: a Markdown link becomes its text."""
    return " ".join(designs.LINK.sub(lambda m: m.group(1), cell).split())


def row_status(section, header, parts):
    def cell(name):
        return plain(parts[header.index(name)]) if name in header and header.index(name) < len(parts) else ""
    if section == "Live":
        since, review = cell("live since"), cell("review on")
        return ", ".join(x for x in (since and f"live since {since}", review and f"review on {review}") if x)
    return cell("status")


def proposal_rows(text):
    """[Proposal] of the Live and Design tables of a board, in board order. The columns by their header names."""
    out = []
    for section, pattern in SECTIONS.items():
        match = pattern.search(text)
        lines = [l for l in match.group(1).splitlines() if l.lstrip().startswith("|")] if match else []
        header = [name.lower() for name in designs.cells(lines[0])] if lines else []
        for line in lines[1:]:
            parts = designs.cells(line)
            link = designs.LINK.search(parts[0]) if parts else None
            if link:
                href = link.group(2)
                folder = href.removeprefix("./").split("/")[0].removesuffix(".md")
                out.append(Proposal(section, " ".join(link.group(1).split()), folder, href,
                                    row_status(section, header, parts)))
    return out


def boards(cfg):
    """[Board] of each readable board of the [docs] table."""
    work = Path(cfg.get("work_root", Path.home())).expanduser()
    out = []
    for name, folder, board in designs.boards(cfg, work):
        if board is None:
            continue
        try:
            rows = proposal_rows(board.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        top = folder.parent if folder.name == "docs" and (folder.parent / ".git").exists() else folder
        project = repo_map.find_project(top, cfg, {})
        key = project.key if project and is_repo(project.key) else None
        out.append(Board(name, key, project.name if project else name, project.org if project else None, rows,
                         project.top if project else None, folder, board))
    return out


def import_log(home):
    """{source: the blob hash of its last row} of the import log of every device."""
    last = {}
    for file in sorted((Path(home) / LOG_DIR).glob("*/*.jsonl")):
        for line in file.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("source"):
                last[row["source"]] = row.get("version")
    return last


def source_id(folder, name):
    """The id of a topic file in the import log: the same on every device."""
    return f"{folder.key or 'folder/' + folder.folder}:{name}"


def pattern_hits(text):
    return [kind for kind, pattern in PATTERNS.items() if pattern.search(text)]


def stays_out(cfg, org):
    """True for the org "skip" and for an org with `notes = false` (D7): its memory stays on the device."""
    return org == "skip" or (cfg.get("orgs", {}).get(org) or {}).get("notes") is False


def left_out(cfg, folder):
    """True when the memory of a folder stays on the device: its org stays out, or `[notes] skip` names it."""
    return stays_out(cfg, folder.org) or folder.skipped


def skip_names(cfg):
    """The folders of `[notes] skip`, as paths under work_root."""
    return {Path(p).as_posix().strip("/") for p in (cfg.get("notes") or {}).get("skip", [])}


def owner_of(path, cfg):
    """(key, repo, org) of a session folder: an org folder of [groups], else its git repo, else a folder of a group
    (key folder/REL), else (None, name, None)."""
    work = Path(cfg.get("work_root", Path.home())).expanduser().resolve()
    real = path.resolve()
    rel = real.relative_to(work) if real.is_relative_to(work) and real != work else None
    groups = cfg.get("groups", {})
    group = rel.parts[0] if rel else None
    if rel and len(rel.parts) == 1 and group in groups:
        return f"org/{groups[group]}", f"{real.name} (org folder)", groups[group]
    project = repo_map.find_project(real, cfg, {}) if (real / ".git").exists() else None
    if project:
        return project.key, project.name, project.org
    if group in groups:
        return f"folder/{rel.as_posix()}", f"{real.name} (no git repo)", groups[group]
    return None, real.name or str(real), None


def memory_folders(cfg, claude_dir, home, user_home=None):
    """[MemoryFolder] of each built-in memory folder with topic files."""
    root = Path(claude_dir) / "projects"
    known = known_folders(cfg, user_home)
    log = import_log(home)
    out = []
    for project_dir in sorted(subfolders(root) if root.is_dir() else [], key=lambda p: p.name):
        memory = project_dir / "memory"
        topic = sorted(p for p in memory.glob("*.md") if p.name != INDEX) if memory.is_dir() else []
        if not topic:
            continue
        path = known.get(project_dir.name)
        key, repo, org = owner_of(path, cfg) if path else (None, project_dir.name, None)
        folder = MemoryFolder(project_dir.name, path, key, repo, org, count=len(topic))
        work = Path(cfg.get("work_root", Path.home())).expanduser().resolve()
        if path and path.resolve().is_relative_to(work):
            folder.skipped = path.resolve().relative_to(work).as_posix() in skip_names(cfg)
        if not left_out(cfg, folder):
            for file in topic:
                version = reads.version(file) or ""
                seen = log.get(source_id(folder, file.name))
                state = "new" if seen is None else "imported" if seen == version else "changed"
                text = file.read_text(encoding="utf-8", errors="replace")
                folder.files.append(TopicFile(file.name, version, state, pattern_hits(text)))
            index = memory / INDEX
            if index.is_file() and pattern_hits(index.read_text(encoding="utf-8", errors="replace")):
                folder.files.append(TopicFile(INDEX, reads.version(index) or "", "index",
                                              pattern_hits(index.read_text(encoding="utf-8", errors="replace"))))
        out.append(folder)
    return out


def is_repo(key):
    """True for host/owner/repo; not for org/ORG, folder/REL, local/REL or None."""
    return bool(key) and not key.startswith(("org/", "folder/", "local/"))


def index_text(home, key):
    """The text of the index note of a repo, or None."""
    note = Path(home) / "knowledge" / "repos" / key / "index.md" if is_repo(key) else None
    return note.read_text(encoding="utf-8") if note and note.is_file() else None


def scan(cfg, home, claude_dir, user_home=None):
    """(boards, memory folders) of this device."""
    return boards(cfg), memory_folders(cfg, claude_dir, home, user_home)


def report(cfg, home, found, today=None, org=None):
    """The Markdown text of `scrat notes scan`."""
    board_list, folders = found
    today = today or date.today()
    rows = {}                   # (org, key or name) -> the cells of one repo row
    def row(org_key, key, repo):
        return rows.setdefault((org_key or "no org", key or repo), {"repo": repo, "key": key, "rows": 0,
                                                                     "missing": 0, "new": 0, "changed": 0,
                                                                     "imported": 0, "hits": 0, "memory": False})
    for board in board_list:
        if stays_out(cfg, board.org):
            continue
        cells = row(board.org, board.key, board.repo)
        text = index_text(home, board.key)
        cells["rows"] += len(board.rows)
        cells["missing"] += sum(text is None or p.folder not in text for p in board.rows)
    skipped, unmatched = [], []
    for folder in folders:
        if left_out(cfg, folder):
            skipped.append(folder)
            continue
        if folder.key is None:
            unmatched.append(folder)
            continue
        cells = row(folder.org, folder.key, folder.repo)
        cells["memory"] = True
        for file in folder.files:
            if file.state in cells:
                cells[file.state] += 1
            cells["hits"] += bool(file.hits)
    orgs = sorted({o for o, _ in rows if org in (None, o)})
    topic = sum(f.count for f in folders)
    indexes = len(list((Path(home) / "knowledge" / "repos").glob("*/*/*/index.md")))
    lines = [f"# Notes scan, {today.isoformat()}", "",
             f"Sources: {len(board_list)} docs boards ({sum(len(b.rows) for b in board_list)} board rows), "
             f"{len(folders)} built-in memory folders ({topic} topic files), {indexes} repo index notes."]
    for org_key in orgs:
        lines += ["", f"## Org {org_key}", "",
                  "| Repo | Index note | Board rows | Not in the index note | Memory: new / changed / imported | "
                  "Pattern hits |", "| --- | --- | --- | --- | --- | --- |"]
        for (o, _), cells in sorted(rows.items(), key=lambda item: item[1]["repo"]):
            if o != org_key:
                continue
            key = cells["key"]
            note = ("yes" if index_text(home, key) is not None else "no") if is_repo(key) else "–"
            memory = f"{cells['new']} / {cells['changed']} / {cells['imported']}" if cells["memory"] else "–"
            lines.append(f"| {cells['repo']} | {note} | {cells['rows']} | {cells['missing']} | {memory} | "
                         f"{cells['hits']} |")
    open_unmatched = [(f, sum(t.state in ("new", "changed") for t in f.files)) for f in unmatched]
    open_unmatched = [(f, n) for f, n in open_unmatched if n]
    if org is None and (skipped or open_unmatched):
        lines += ["", "## Not imported", ""]
        lines += [f"- left out by `[notes] skip`: {f.repo} ({f.count} files)" if f.skipped else
                  f"- org {f.org} (its memory stays on this device, D7): {f.repo} ({f.count} files)" for f in skipped]
        lines += [f"- no repo and no org folder: {f.folder} ({n} of {f.count} files new or changed)"
                  for f, n in open_unmatched]
    hits = [(f, t) for f in folders if not left_out(cfg, f) and org in (None, f.org) for t in f.files if t.hits]
    if hits:
        lines += ["", "## Pattern hits", "", "The file and the kind only. Move each value to the credentials store "
                  "before its import; the note keeps the catalog name.", ""]
        lines += [f"- {f.repo}: {t.name} ({', '.join(t.hits)})" for f, t in hits]
    shown = [c for (o, _), c in rows.items() if o in orgs]
    lines += ["", "Next: " + "; ".join([
        f"{sum(1 for c in shown if is_repo(c['key']) and index_text(home, c['key']) is None)} "
        "repos with no index note",
        f"{sum(c['missing'] for c in shown)} board rows not in their index note",
        f"{sum(c['new'] + c['changed'] for c in shown)} memory files new or changed",
        f"{len(hits)} files with pattern hits"]) + ". `scrat notes build` writes the index note of each repo with "
        "a board, and its Proposals block (a preview without --apply); the skill `scrat-build-notes` imports the "
        "memory files; `scrat notes point` then sends new memory of the folder into the notes."]
    return "\n".join(lines)


def run(cfg, home, claude_dir, org=None):
    return report(cfg, home, scan(cfg, home, claude_dir), org=org)
