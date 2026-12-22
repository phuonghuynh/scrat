"""The pointer of the built-in memory into the notes (owner request, 2026-12-22; scrat-docs proposal
202612221228-notes-build, P4). Standard library only.

- A session folder whose built-in memory had its first import round (one file of it in the import log) gets
  `autoMemoryDirectory` in its `.claude/settings.local.json` (D6): knowledge/repos/KEY/memory for a repo, and
  knowledge/ORG/memory for an org folder or a folder of a group that is not a repo (D5). Each worktree of the repo
  gets it too: a worktree has no copy of the git-ignored file.
- Other keys of the settings file stay. A pointer with another value is never replaced. When git does not ignore the
  file, it goes into .git/info/exclude (on this device only, never into the repo).
- A new memory folder gets a MEMORY.md with one line for each note that the import wrote from the old folder, so a
  session still loads the map of its facts.
- The old folder stays: Claude Code no longer reads it. Until each session of the folder starts again, older
  sessions can still write there (a busy repo never reaches "nothing new", so the pointer does not wait for it).
  Such a file shows as new in `scrat notes scan` and here; import it with the skill.
- Basic Memory adds frontmatter keys (permalink, and title and type when missing) to each new file at its first
  index. The owner accepted this on 2026-12-22: Claude Code reads the files as before.
- `scrat notes point [--apply]` shows or writes them; `scrat install` and the daily sync add the missing ones. Each
  needs an import log in the home: with none, nothing is pointed.
"""
import json
from pathlib import Path
import re
import subprocess

from . import notes_scan

KEY = "autoMemoryDirectory"
SETTINGS = Path(".claude") / "settings.local.json"
TITLE = re.compile(r"^title:\s*[\"']?(.+?)[\"']?\s*$|^# (.+)$", re.M)


def git(path, *args):
    out = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, timeout=10)
    return out.returncode, out.stdout.strip()


def memory_dir(home, folder):
    """The memory folder in the notes of a memory folder's owner, or None."""
    knowledge = Path(home) / "knowledge"
    if notes_scan.is_repo(folder.key):
        return knowledge / "repos" / folder.key / "memory"
    if folder.key and folder.key.startswith(("org/", "folder/")) and folder.org:
        return knowledge / folder.org / "memory"
    return None


def worktrees(path):
    """The session folder and the other worktrees of its repo."""
    code, out = git(path, "worktree", "list", "--porcelain")
    found = [Path(line[9:]) for line in out.splitlines() if line.startswith("worktree ")] if code == 0 else []
    return [path] + [p for p in found if p.resolve() != Path(path).resolve()]


def log_rows(home):
    rows = []
    for file in sorted((Path(home) / notes_scan.LOG_DIR).glob("*/*.jsonl")):
        for line in file.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def note_title(home, rel):
    file = Path(home) / "knowledge" / rel
    try:
        match = TITLE.search(file.read_text(encoding="utf-8"))
    except OSError:
        return rel
    return (match.group(1) or match.group(2)).strip() if match else rel


def seed_text(home, folder, rows):
    """The MEMORY.md of a new memory folder: a line for each note that the import wrote from the old folder."""
    prefix = notes_scan.source_id(folder, "")
    targets = []
    for row in rows:
        target = row.get("target")
        if str(row.get("source", "")).startswith(prefix) and row.get("action") == "write" and target not in targets:
            targets.append(target)
    lines = [f"# Memory of {folder.repo}", "",
             "Claude Code writes this folder in the notes repo (notes build P4). The facts of the older memory folder",
             "of this device are in these notes:", ""]
    lines += [f"- {note_title(home, t)}: `bm_read` in `main`: `{t}`" for t in targets] or ["- (none)"]
    return "\n".join(lines) + "\n"


def state(path, target):
    """add, keep, other (another value) or bad (the settings file is not a JSON object)."""
    file = Path(path) / SETTINGS
    if not file.exists():
        return "add"
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "bad"
    if not isinstance(data, dict):
        return "bad"
    value = data.get(KEY)
    if not value:
        return "add"
    return "keep" if Path(value).expanduser().resolve() == Path(target).resolve() else "other"


def exclude(path):
    """Put the settings file into .git/info/exclude when git does not ignore it. Returns True when it added it."""
    code, top = git(path, "rev-parse", "--show-toplevel")
    if code != 0:
        return False                    # not a git repo: nothing to ignore
    if git(path, "check-ignore", "-q", SETTINGS.as_posix())[0] == 0:
        return False
    code, rel = git(path, "rev-parse", "--git-path", "info/exclude")
    file = Path(rel) if Path(rel).is_absolute() else Path(path) / rel
    file.parent.mkdir(parents=True, exist_ok=True)
    text = file.read_text(encoding="utf-8") if file.exists() else ""
    line = "/" + SETTINGS.as_posix()
    if line not in text.splitlines():
        file.write_text(text + ("" if text.endswith("\n") or not text else "\n") + line + "\n", encoding="utf-8")
    return True


def write(path, target, seed):
    """Write the pointer into the settings file of a session folder, make the memory folder, seed its MEMORY.md."""
    file = Path(path) / SETTINGS
    data = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}
    data[KEY] = Path(target).resolve().as_posix()
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    Path(target).mkdir(parents=True, exist_ok=True)
    index = Path(target) / notes_scan.INDEX
    if not index.exists():
        index.write_text(seed, encoding="utf-8")
    return exclude(path)


def plan(cfg, home, claude_dir):
    """([(folder, session path, target, state)], [(folder, new or changed count)]) of this device."""
    if not (Path(home) / notes_scan.LOG_DIR).is_dir():
        return [], []
    points, waiting = [], []
    for folder in notes_scan.memory_folders(cfg, claude_dir, home):
        target = memory_dir(home, folder)
        if notes_scan.stays_out(cfg, folder.org) or folder.path is None or target is None:
            continue
        open_files = sum(t.state in ("new", "changed") for t in folder.files)
        if not any(t.state == "imported" for t in folder.files):
            waiting.append((folder, open_files))
            continue
        paths = worktrees(folder.path) if notes_scan.is_repo(folder.key) else [folder.path]
        states = [(p, state(p, target)) for p in paths]
        points += [(folder, p, target, s) for p, s in states]
    return points, waiting


def run(cfg, home, claude_dir, apply=False):
    """The report lines of `scrat notes point`."""
    points, waiting = plan(cfg, home, claude_dir)
    if not points and not waiting:
        return ["Notes pointer: nothing to point (no import log, or no imported memory folder on this device)."]
    rows = log_rows(home) if apply else []
    lines = []
    for folder, path, target, now in points:
        rel = target.relative_to(Path(home)).as_posix()
        if now == "add" and apply:
            added = write(path, target, seed_text(home, folder, rows))
            lines.append(f"- pointed: {path} -> {rel}" + (" (settings file added to .git/info/exclude)" if added else ""))
        elif now == "other":
            lines.append(f"- other pointer: {path}: its {KEY} names another folder; it stays")
        elif now == "bad":
            lines.append(f"- bad settings: {path / SETTINGS} is not a JSON object; fix it by hand")
        else:
            lines.append(f"- {'keep' if now == 'keep' else 'to point'}: {path} -> {rel}")
        new = sum(t.state in ("new", "changed") for t in folder.files)
        if new:
            lines.append(f"  the old folder has {new} new or changed files: import them with "
                         f"/scrat-build-notes {folder.repo}")
    lines += [f"- not yet: {f.repo} ({n} memory files, none imported): run /scrat-build-notes {f.repo} first"
              for f, n in waiting]
    to_point = sum(now == "add" for *_, now in points)
    kept = sum(now == "keep" for *_, now in points)
    head = (f"Notes pointer: {kept + to_point} pointed ({to_point} new), " if apply else
            f"Notes pointer: {kept} pointed, {to_point} to point, ") + f"{len(waiting)} not imported yet."
    tail = ["", "Run `scrat notes point --apply` to write them. A new session in the folder then writes its memory "
            "into the notes."] if to_point and not apply else []
    return [head, *lines, *tail]


def apply_missing(home, cfg, claude_dir):
    """The daily sync: write the pointers that are missing. Returns the count."""
    points, _ = plan(cfg, home, claude_dir)
    missing = [p for p in points if p[3] == "add"]
    if missing:
        rows = log_rows(home)
        for folder, path, target, _ in missing:
            write(path, target, seed_text(home, folder, rows))
    return len(missing)
