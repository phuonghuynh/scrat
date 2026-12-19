"""The agent files: skills, subagents, slash commands (commands/*.md) and global rules, kept in agents/ of the notes
repo and installed for the user.

macOS and Linux get symlinks, Windows gets directory junctions for skills and copies for files. CLAUDE.md gets one
import line. A file in the way is backed up in <claude home>/scrat-backup/<time>/, never next to it: a backup folder
inside the skills folder would load as a second skill. The Claude home is CLAUDE_CONFIG_DIR, else ~/.claude.
Standard library only.
"""
from datetime import datetime
import filecmp
import os
from pathlib import Path
import shutil
import subprocess

WINDOWS = os.name == "nt"
SKIP = {".DS_Store", "__pycache__", ".git"}
MARK = "<!-- Managed by scrat (scrat install): the global rules live in the notes repo. -->"
MARKS = (MARK, "<!-- Managed by agent-memory")       # the older form counts too


def claude_home():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def items(agents=None):
    """(kind, source, target, mode) for every managed item."""
    agents = Path(agents or default_agents())
    home, out = claude_home(), []
    for skill in sorted(p for p in (agents / "claude" / "skills").glob("*") if p.is_dir()):
        out.append(("skill", skill, home / "skills" / skill.name, "junction" if WINDOWS else "symlink"))
    for sub in sorted((agents / "claude" / "agents").glob("*.md")):
        out.append(("subagent", sub, home / "agents" / sub.name, "copy" if WINDOWS else "symlink"))
    for alias in sorted((agents / "claude" / "commands").glob("*.md")):       # your slash commands
        out.append(("command", alias, home / "commands" / alias.name, "copy" if WINDOWS else "symlink"))
    rules = agents / "claude" / "CLAUDE.md"
    if rules.is_file():
        out.append(("rules", rules, home / "CLAUDE.md", "import"))
    codex = agents / "codex" / "AGENTS.md"
    if codex.is_file():
        target = codex_home() / "AGENTS.md"
        override = target.with_name("AGENTS.override.md")
        out.append(("codex", codex, override if override.exists() else target, "copy"))
    return out


def default_agents():
    from . import repo_map
    return repo_map.ROOT / "agents"


def import_text(src):
    return f"{MARK}\n@{src.resolve().as_posix()}\n"


def is_link(path):
    return path.is_symlink() or os.path.isjunction(path)


def same(a, b):
    """The same content: one file, or a folder tree (SKIP names left out)."""
    if a.is_file() and b.is_file():
        return filecmp.cmp(a, b, shallow=False)
    if a.is_dir() and b.is_dir():
        names_a = sorted(n for n in os.listdir(a) if n not in SKIP)
        names_b = sorted(n for n in os.listdir(b) if n not in SKIP)
        return names_a == names_b and all(same(a / n, b / n) for n in names_a)
    return False


def state(src, target, mode):
    """ok, missing, broken, elsewhere (a link to another place), same (content, not yet a link) or differs."""
    if mode == "import":
        if not target.is_file():
            return "missing"
        text = target.read_text(encoding="utf-8")
        if f"@{src.resolve().as_posix()}" in text.splitlines():
            return "ok"
        return "same" if text == src.read_text(encoding="utf-8") else "differs"
    if is_link(target):
        if not target.exists():
            return "broken"
        return "ok" if Path(os.path.realpath(target)) == src.resolve() else "elsewhere"
    if not target.exists():
        return "missing"
    if same(src, target):
        return "ok" if mode == "copy" else "same"
    return "differs"


def drift(agents=None):
    """The items that are not in step with the repo: [(kind, name, state)]."""
    return [(kind, src.name, s) for kind, src, target, mode in items(agents)
            if (s := state(src, target, mode)) != "ok"]


def backup(target, stamp):
    folder = claude_home() / "scrat-backup" / stamp
    dest = folder / target.relative_to(target.anchor)          # keep the full path under the backup folder
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(target), dest)
    return dest


def unlink(target):
    if target.is_symlink() or not target.is_dir():
        target.unlink()
    else:
        os.rmdir(target)                                        # a Windows junction


def place(src, target, mode):
    """Make the link, junction, copy or import line. Return the mode used."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if mode == "import":
        target.write_text(import_text(src), encoding="utf-8")
        return mode
    if mode == "symlink":
        try:
            os.symlink(src.resolve(), target, target_is_directory=src.is_dir())
            return mode
        except OSError:
            mode = "copy"
    if mode == "junction":
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(target), str(src.resolve())], capture_output=True)
        if made.returncode == 0:
            return mode
        mode = "copy"
    if src.is_dir():
        shutil.copytree(src, target, ignore=shutil.ignore_patterns(*SKIP))
    else:
        shutil.copy2(src, target)
    return "copy"


def install(apply=False, replace=False, agents=None):
    """Return report lines. Without apply it changes nothing."""
    stamp, report = datetime.now().strftime("%Y%m%d-%H%M%S"), []
    for kind, src, target, mode in items(agents):
        s = state(src, target, mode)
        action = {"ok": "keep", "missing": "make", "broken": "fix", "same": "back up, then link",
                  "elsewhere": "replace" if replace else "skip (a link to another place; use --replace)",
                  "differs": "back up, then replace" if replace else "skip (differs; use --replace)"}[s]
        line = f"{kind:<9} {src.name:<22} {mode:<8} {s:<9} -> {action}: {target}"
        if apply and not action.startswith(("keep", "skip")):
            if s == "broken" or (s == "elsewhere" and is_link(target)):
                unlink(target)
            elif s in ("same", "differs", "elsewhere"):
                line += f" (backup: {backup(target, stamp)})"
            used = place(src, target, mode)
            line += "" if used == mode else f" (made a {used})"
        report.append(line)
    return report


def remove(apply=False, agents=None):
    """Take out the links, junctions and the import line that install made; copies stay."""
    report = []
    for kind, src, target, mode in items(agents):
        if mode == "import" and state(src, target, mode) == "ok":
            report.append(f"remove the import file {target} (restore your old file from scrat-backup)")
            if apply:
                target.unlink()
        elif mode in ("symlink", "junction") and is_link(target) and state(src, target, mode) in ("ok", "broken"):
            report.append(f"remove the link {target}")
            if apply:
                unlink(target)
    return report


def import_home(apply=False, agents=None):
    """Copy the current home files into agents/ (once). A file that is there already and differs is reported."""
    agents = Path(agents or default_agents())
    home, report, pairs = claude_home(), [], []
    for skill in sorted(p for p in (home / "skills").glob("*") if p.is_dir() and not p.is_symlink()):
        if skill.name in ("synced", ".trash") or not (skill / "SKILL.md").is_file():
            continue
        pairs.append((skill, agents / "claude" / "skills" / skill.name))
    for kind in ("agents", "commands"):
        pairs += [(f, agents / "claude" / kind / f.name) for f in sorted((home / kind).glob("*.md"))
                  if not f.is_symlink()]
    rules = home / "CLAUDE.md"
    if rules.is_file() and not any(m in rules.read_text(encoding="utf-8") for m in MARKS):
        pairs.append((rules, agents / "claude" / "CLAUDE.md"))
    codex = codex_home() / "AGENTS.md"
    if codex.with_name("AGENTS.override.md").is_file():
        codex = codex.with_name("AGENTS.override.md")
    if codex.is_file():
        pairs.append((codex, agents / "codex" / "AGENTS.md"))
    for src, dest in pairs:
        if dest.exists():
            report.append(f"{'same' if same(src, dest) else 'DIFFERS, kept the repo copy'}: {dest.relative_to(agents.parent)}")
            continue
        report.append(f"copy {src} -> {dest.relative_to(agents.parent)}")
        if apply:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dest, ignore=shutil.ignore_patterns(*SKIP))
            else:
                shutil.copy2(src, dest)
    return report
