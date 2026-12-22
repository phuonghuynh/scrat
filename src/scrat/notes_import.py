"""The import of the built-in memory into the notes (owner request, 2026-12-22; scrat-docs proposal
202612221228-notes-build, P3). Standard library only. The skill `scrat-build-notes` uses these commands:

- `scrat notes files REPO [--all]`: the topic files of the built-in memory of one repo (or org folder), with their
  source ID, state, type, pattern hits and path, so the agent can read them. Read only.
- `scrat notes log SOURCE... --action write|rule|move|drop [--target T]`: one import log row for each source file
  (logs/notes/DEVICE/YYYY-MM.jsonl, D11): time, device, source, blob hash, action, target. No note text. A write
  needs a target note under knowledge/ with no pattern hit, so a value of a source file never enters the notes. A
  move names a place outside the notes that the owner chose, such as a file of another private repo.
- `scrat notes check`: the pre-commit check of the notes repo (D9). It scans the staged files for the patterns of
  the scan and stops the commit on a hit (the file and the kind, never the value).
- The hook: `.git/hooks/pre-commit` of the notes repo, written by `scrat install --apply` and by the daily sync.
  A pre-commit hook that scrat did not write is never replaced.
"""
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import subprocess

from . import notes_scan
from . import repo_map

ACTIONS = ("write", "rule", "move", "drop")
HOOK_MARK = "scrat pre-commit, written by scrat install: the secret check of the notes (notes build D9)"
TYPE = re.compile(r"^\s*type:\s*(\w+)", re.M)


# ---- files and the import log ---------------------------------------------------------------------------------------

def topic_path(claude_dir, folder, name):
    return Path(claude_dir) / "projects" / folder.folder / "memory" / name


def matches(folder, repo):
    return repo in (folder.key, folder.folder, folder.repo, folder.repo.split(" (")[0])


def files(cfg, home, claude_dir, repo, everything=False):
    """(the memory folders of the repo, [(folder, topic file, path)]): new and changed files, or all with
    everything. An org whose memory stays on the device gives no file."""
    folders = [f for f in notes_scan.memory_folders(cfg, claude_dir, home) if matches(f, repo)]
    out = []
    for folder in folders:
        for topic in folder.files:
            if topic.state != "index" and (everything or topic.state != "imported"):
                out.append((folder, topic, topic_path(claude_dir, folder, topic.name)))
    return folders, out


def files_report(cfg, home, claude_dir, repo, everything=False):
    folders, rows = files(cfg, home, claude_dir, repo, everything)
    if not folders:
        return f"No built-in memory folder matches {repo}. `scrat notes scan` lists the repos."
    if all(notes_scan.left_out(cfg, f) for f in folders):
        why = "`[notes] skip` names it" if folders[0].skipped else f"org {folders[0].org}, D7"
        return f"The memory of {repo} stays on this device ({why}): no import."
    lines = [f"# Memory files: {repo}, {len(rows)} {'files' if everything else 'new or changed'}", "",
             "Read each file before you sort it. Source is the ID for `scrat notes log`.", "",
             "| # | State | Type | Source | Hits | File |", "| --- | --- | --- | --- | --- | --- |"]
    for n, (folder, topic, path) in enumerate(rows, 1):
        kind = TYPE.search(path.read_text(encoding="utf-8", errors="replace"))
        lines.append(f"| {n} | {topic.state} | {kind.group(1) if kind else '–'} | "
                     f"{notes_scan.source_id(folder, topic.name)} | {', '.join(topic.hits) or '–'} | {path} |")
    if not rows:
        lines.append("| – | Nothing new: each file is in the import log at its current version. | | | | |")
    return "\n".join(lines)


def sources(cfg, home, claude_dir):
    """{source ID: (topic file, path)} of every memory folder that is not left out."""
    out = {}
    for folder in notes_scan.memory_folders(cfg, claude_dir, home):
        for topic in folder.files:
            if topic.state != "index":
                out[notes_scan.source_id(folder, topic.name)] = (topic, topic_path(claude_dir, folder, topic.name))
    return out


def check_target(home, action, target):
    """The target as it goes into the log, or SystemExit with the reason."""
    if action == "drop":
        return target or ""
    if not target or "\n" in target:
        raise SystemExit(f"--target is needed for {action}: a note under knowledge/, the CLAUDE.md of the rule, or "
                         "the place outside the notes of a move")
    if action in ("rule", "move"):
        return target
    knowledge = (Path(home) / "knowledge").resolve()
    note = (knowledge / target).resolve()
    if not note.is_relative_to(knowledge) or note.suffix != ".md" or not note.is_file():
        raise SystemExit(f"{target}: write the note first; the target is a Markdown note under knowledge/")
    hits = notes_scan.pattern_hits(note.read_text(encoding="utf-8", errors="replace"))
    if hits:
        raise SystemExit(f"{target} has a pattern hit ({', '.join(hits)}): move the value to the credentials store, "
                         "keep only its catalog name in the note, then log again")
    return note.relative_to(knowledge).as_posix()


def log(cfg, local, home, claude_dir, ids, action, target=None, now=None):
    """Write one import log row for each source ID. Returns the report lines."""
    if action not in ACTIONS:
        raise SystemExit(f"--action is one of {', '.join(ACTIONS)}")
    if not ids:
        raise SystemExit("Give the source IDs from `scrat notes files REPO`")
    known = sources(cfg, home, claude_dir)
    missing = [i for i in ids if i not in known]
    if missing:
        raise SystemExit(f"Unknown source IDs: {', '.join(missing)}. `scrat notes files REPO` lists them.")
    target = check_target(home, action, target)
    now = now or datetime.now().astimezone()
    device = repo_map.device_name(local)
    file = Path(home) / notes_scan.LOG_DIR / device / f"{now:%Y-%m}.jsonl"
    file.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    with open(file, "a", encoding="utf-8") as out:
        for source in ids:
            topic, _ = known[source]
            out.write(json.dumps({"time": now.isoformat(timespec="seconds"), "device": device, "source": source,
                                  "version": topic.version, "action": action, "target": target}) + "\n")
            note = f" (the source has a {', '.join(topic.hits)}: it stays out of the note)" if topic.hits else ""
            lines.append(f"Logged: {source} {action}{' -> ' + target if target else ''}{note}")
    return lines


# ---- the pre-commit check -------------------------------------------------------------------------------------------

def git(repo, *args, data=False):
    out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=30)
    return out.stdout if data else out.stdout.decode("utf-8", "replace").strip()


def staged_hits(repo):
    """[(path, kinds)] of the staged files (added, copied, changed, renamed) with a pattern hit."""
    names = [n for n in git(repo, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split("\0") if n]
    out = []
    for name in names:
        text = git(repo, "show", f":{name}", data=True).decode("utf-8", "replace")
        kinds = notes_scan.pattern_hits(text)
        if kinds:
            out.append((name, kinds))
    return out


def check(repo):
    """(the report lines, the exit code) of `scrat notes check`: 1 on a hit."""
    hits = staged_hits(repo)
    if not hits:
        return [], 0
    lines = [f"pre-commit: {name} ({', '.join(kinds)})" for name, kinds in hits]
    lines.append(f"pre-commit: {len(hits)} staged files have a pattern hit. Move each value to the credentials store; "
                 "the note keeps only its catalog name. Then stage the file again.")
    return lines, 1


def hook_file(home):
    hooks = git(home, "rev-parse", "--git-path", "hooks")
    if not hooks:
        return None
    path = Path(hooks)
    return (path if path.is_absolute() else Path(home) / path) / "pre-commit"


def hook_text(home, command=None):
    command = command or f'"{(shutil.which("scrat") or "scrat").replace(chr(92), "/")}"'
    return (f"#!/bin/sh\n# {HOOK_MARK}. A pattern hit stops the commit.\n"
            f'{command} --home "{Path(home).as_posix()}" notes check || exit 1\n')


def hook_state(home, command=None):
    """keep, add, update, other (a hook that scrat did not write) or None (not a git repo)."""
    hook = hook_file(home)
    if hook is None:
        return None
    if not hook.exists():
        return "add"
    text = hook.read_text(encoding="utf-8", errors="replace")
    if HOOK_MARK not in text:
        return "other"
    return "keep" if text == hook_text(home, command) else "update"


def install_hook(home, apply=False, command=None):
    """The report line of the pre-commit check; with apply, write the hook when it is missing or old."""
    state = hook_state(home, command)
    if state is None:
        return "notes pre-commit check: the home is not a git repo"
    hook = hook_file(home)
    if apply and state in ("add", "update"):
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text(hook_text(home, command), encoding="utf-8", newline="\n")
        hook.chmod(0o755)
    if state == "other":
        return f"notes pre-commit check: {hook} exists and is not ours: add `scrat notes check` to it by hand"
    return f"notes pre-commit check {state}: {hook}"
