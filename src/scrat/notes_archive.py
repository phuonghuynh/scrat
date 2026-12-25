"""`scrat notes retire PATH --reason "..."` and `scrat notes restore PATH` (scrat-docs proposal 202612221630-notes-retire,
P2). A preview without --apply; the owner decides each note.

- retire moves knowledge/PATH to archive/PATH of the notes repo: in git, out of the search. Its frontmatter gets the day,
  the reason and the link lines that it takes out of the index notes and the memory maps (MEMORY.md).
- A design hub note is refused: the start hook shows it. With --new-hub PATH, the links point to the new hub.
- restore moves it back, takes these frontmatter lines out, and prints the link lines to add again.
Both write one row to the quality log (paths and versions, and the owner's reason), then index the notes again.
"""
from datetime import date
import json
from pathlib import Path
import posixpath
import re

from . import freshness
from . import notes_retire
from . import reads
from . import repo_map

HEAD = re.compile(r"\A---\n(.*?\n)---\n", re.S)
MARKS = re.compile(r"^retired(?:_reason|_links)?: .*\n", re.M)
MAP_LINK = re.compile(r"\]\(([^)\s#]+\.md)\)")


def note_path(home, area, rel):
    """(the clean relative path, the file). SystemExit for a path outside the area, a task copy or no Markdown."""
    root = (Path(home) / area).resolve()
    rel = str(rel).replace("\\", "/").removeprefix(f"{area}/").strip("/")
    file = (root / rel).resolve()
    if not file.is_relative_to(root) or file.suffix != ".md" or rel.startswith(freshness.SKIP):
        raise SystemExit(f"{rel}: give a Markdown note under {area}/, not a task file")
    return file.relative_to(root).as_posix(), file


def link_lines(texts, rel):
    """{note: [its lines that link the note rel]} of the index notes and the memory maps."""
    out = {}
    for name, text in texts.items():
        if name == rel or not name.endswith(("/index.md", "MEMORY.md")):
            continue
        folder = posixpath.dirname(name)
        def links(line):
            if rel in notes_retire.LINK.findall(line):
                return True
            return any(posixpath.normpath(posixpath.join(folder, target)) == rel for target in MAP_LINK.findall(line))
        found = [line for line in text.splitlines() if line.lstrip().startswith("-") and links(line)]
        if found:
            out[name] = found
    return out


def mark(text, day, reason, lines):
    """The note text with the retired lines in its frontmatter. JSON strings and lists are valid YAML."""
    rows = f"retired: {day.isoformat()}\nretired_reason: {json.dumps(reason, ensure_ascii=False)}\n"
    if lines:
        rows += f"retired_links: {json.dumps([f'{n}: {line}' for n, found in lines.items() for line in found], ensure_ascii=False)}\n"
    head = HEAD.match(text)
    if head:
        return f"---\n{MARKS.sub('', head.group(1))}{rows}---\n{text[head.end():]}"
    return f"---\n{rows}---\n{text}"


def unmark(text):
    """(the note text with no retired lines, the link lines that it had)."""
    head = HEAD.match(text)
    if not head:
        return text, []
    found = re.search(r"^retired_links: (.*)$", head.group(1), re.M)
    try:
        lines = json.loads(found.group(1)) if found else []
    except ValueError:
        lines = []
    rest = MARKS.sub("", head.group(1))
    return (f"---\n{rest}---\n" if rest.strip() else "") + text[head.end():], lines


def log_step(rel, step, before, after, reason=None):
    from . import agent_hook
    agent_hook.log_event({}, None, "fix", quality=True, repo=reads.MEMORY, path=rel, step=step, before=before, after=after,
                         way="a", by="owner", **({"reason": reason} if reason else {}))


def index_again(home, cfg, index):
    from . import memory
    try:
        (index or memory.index)(home, cfg)
        return "The search index is up to date."
    except Exception as error:                      # Docker is off: the move is done, the index waits
        return f"The index did not run ({type(error).__name__}). Start the stack, then: scrat memory index"


def retire(cfg, home, path, reason, apply=False, new_hub=None, today=None, index=None):
    today = today or date.today()
    reason = " ".join((reason or "").split())
    if not reason:
        raise SystemExit('Give the reason in one line: --reason "..."')
    rel, file = note_path(home, "knowledge", path)
    if not file.is_file():
        raise SystemExit(f"No note knowledge/{rel}")
    target = Path(home) / "archive" / rel
    if target.exists():
        raise SystemExit(f"archive/{rel} is there already: move it away by hand first")
    texts = notes_retire.notes(home)
    if rel in {(org or {}).get("hub") for org in cfg.get("orgs", {}).values() if isinstance(org, dict)}:
        raise SystemExit(f"{rel} is the hub of an org: set the new hub in [orgs.NAME] of scrat.toml first")
    if new_hub:
        new_hub, hub_file = note_path(home, "knowledge", new_hub)
        if new_hub == rel or not hub_file.is_file():
            raise SystemExit(f"--new-hub {new_hub}: give another note that exists")
    elif rel in notes_retire.linked(texts)[1]:
        raise SystemExit(f"{rel} is a design hub note: the start hook shows it. Name the note that replaces it: --new-hub PATH")
    lines = link_lines(texts, rel)
    out = [f"{'Moved' if apply else 'Would move'} knowledge/{rel} to archive/{rel}"]
    for name, found in lines.items():
        out.append(f"{'Changed' if apply else 'Would change'} {name}: {len(found)} link line(s) "
                   + (f"to {new_hub}" if new_hub else "out"))
    named = [n for n, t in texts.items() if n != rel and n not in lines and rel in t]
    if named:
        out.append(f"These notes name it too; check them by hand: {', '.join(named)}")
    if not apply:
        return out + ["Nothing was written. Give --apply to do it."]
    before = reads.version(file)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(mark(texts[rel], today, reason, lines), encoding="utf-8")
    for name, found in lines.items():
        kept = []
        for line in texts[name].splitlines(keepends=True):
            if line.rstrip("\r\n") not in found:
                kept.append(line)
            elif new_hub and f"`{rel}`" in line:
                changed = line.replace(f"`{rel}`", f"`{new_hub}`")
                if changed not in texts[name].splitlines(keepends=True):        # the new hub has a line already
                    kept.append(changed)
        (Path(home) / "knowledge" / name).write_text("".join(kept), encoding="utf-8")
    file.unlink()
    log_step(rel, "retired", before, None, reason)
    return out + [index_again(home, cfg, index), "Not committed: scrat publish needs the owner's approval."]


def restore(cfg, home, path, apply=False, index=None):
    rel, file = note_path(home, "archive", path)
    if not file.is_file():
        raise SystemExit(f"No retired note archive/{rel}")
    target = Path(home) / "knowledge" / rel
    if target.exists():
        raise SystemExit(f"knowledge/{rel} is there already")
    text, links = unmark(file.read_text(encoding="utf-8"))
    out = [f"{'Moved' if apply else 'Would move'} archive/{rel} to knowledge/{rel}"]
    if links:
        out += ["Add these link lines again:", *(f"  {line}" for line in links)]
    if not apply:
        return out + ["Nothing was written. Give --apply to do it."]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    file.unlink()
    log_step(rel, "restored", None, reads.version(target))
    return out + [index_again(home, cfg, index), "Not committed: scrat publish needs the owner's approval."]


def weekly_step(cfg, home):
    """(the text, the numbers) of the weekly step `retire`: counts only."""
    candidates, _, count = notes_retire.plan(cfg, home)
    kinds = {k: sum(k in c.kinds for c in candidates) for k in notes_retire.ORDER}
    shown = ", ".join(f"{k} {n}" for k, n in kinds.items() if n) or "none"
    return f"{count} notes, {len(candidates)} candidates: {shown}. The list: scrat notes retire-plan.", \
        {"retire_candidates": len(candidates)}
