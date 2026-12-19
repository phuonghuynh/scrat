"""Decision records of the docs of a repo, for the start hook. Standard library only.

The start hook gives one line: the record count of each area and the paths of the area lists. No titles: a long
list costs context. It reads folder names only: no git process, no file content.
A record is explanation/<area>/NNNN-short-name.md of a docs checkout of the [docs] table inside the project folder
(a docs folder in the notes repo itself counts too).
"""
import os
from pathlib import Path
import re

AREAS = ("architecture", "technical", "ui", "security")
RECORD = re.compile(r"^\d{4}-[^/\\]+\.md$")


def docs_checkouts(project, cfg):
    """(docs key, checkout) of each [docs] entry that is the project folder or inside it."""
    work = Path(cfg.get("work_root", Path.home())).expanduser()
    top = Path(os.path.realpath(project.top))
    out = []
    for name, rel in cfg.get("docs", {}).items():
        root = Path(os.path.realpath(work / rel))
        if root == top or root.is_relative_to(top):
            out.append((name, root))
    return out


def explanation_dir(root):
    for folder in (root / "explanation", root / "docs" / "explanation"):
        if folder.is_dir():
            return folder
    return None


def counts(explanation):
    """{area: number of records}, areas with records only, in the order of AREAS."""
    out = {}
    for area in AREAS:
        try:
            names = os.listdir(explanation / area)
        except OSError:
            continue
        found = sum(1 for name in names if RECORD.match(name))
        if found:
            out[area] = found
    return out


def start_line(project, cfg):
    """One line for the start hook, or "" when the docs of the project have no record."""
    top = Path(os.path.realpath(project.top))
    parts, lists = [], []
    for name, root in docs_checkouts(project, cfg):
        explanation = explanation_dir(root)
        found = counts(explanation) if explanation else {}
        if not found:
            continue
        parts.append(f"{name}: " + ", ".join(f"{area} {n}" for area, n in found.items()))
        architecture = explanation.parent / "reference" / "architecture" / "index.md"
        if architecture.is_file():
            lists.append(architecture.relative_to(top).as_posix())
        lists += [(explanation / area / "index.md").relative_to(top).as_posix() for area in found]
    if not parts:
        return ""
    return ("Decision records (" + "; ".join(parts) + "). Before a design change, read " + ", ".join(lists)
            + ", then the records that the change touches.")
