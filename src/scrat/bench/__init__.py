"""The benchmarks of scrat: `scrat bench search` (search.py) and `scrat bench hooks` (hooks.py). Standard library only.

This module holds the shared parts: the results file (one table for each benchmark), the kit version and the machine.
"""
from pathlib import Path
import math
import platform
import re
import subprocess

from .. import __version__

HERE = Path(__file__).resolve().parent
ID = re.compile(r"[a-z0-9][a-z0-9-]{1,60}")
RESULTS_HEAD = "# Benchmark results\n\nOne row for each run of a benchmark: see README.md.\n"
SECTIONS = {"search": ("## Note search (scrat bench search)", ["Date", "Kit", "Basic Memory", "Model", "Machine",
                                                               "Cases", "recall@5", "MRR", "Search median / p95",
                                                               "First search", "Note"]),
            "hooks": ("## Hook behavior (scrat bench hooks)", ["Date", "Kit", "Machine", "Sessions", "Checks",
                                                               "Correct", "Missed stops", "False stops",
                                                               "Hook median / p95", "Note"])}


def percentile(values, share):
    """Nearest rank."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def kit_version():
    """The scrat version, with the commit when the code runs from a git checkout (+local: changes not committed)."""
    def git(*args):
        try:
            out = subprocess.run(["git", "-C", str(HERE), *args], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return ""
        return out.stdout.strip() if out.returncode == 0 else ""
    head = git("rev-parse", "--short", "HEAD")
    if not head:
        return __version__
    return f"{__version__} {head}" + ("+local" if git("status", "--porcelain", "--", ".") else "")


def machine():
    return f"{platform.system()} {platform.machine()}"


def append_row(path, bench, cells):
    """Add one row to the table of a benchmark in the results file. The file and the table are made when missing."""
    path, (title, head) = Path(path), SECTIONS[bench]
    lines = (path.read_text(encoding="utf-8") if path.is_file() else RESULTS_HEAD).rstrip("\n").split("\n")
    row = "| " + " | ".join(" ".join(str(c if c is not None else "").replace("|", "/").split()) for c in cells) + " |"
    if title not in lines:
        lines += ["", title, "", "| " + " | ".join(head) + " |", "|" + " --- |" * len(head), row]
    else:
        start = lines.index(title)
        end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
        last = max((i for i in range(start, end) if lines[i].startswith("|")), default=end - 1)
        lines.insert(last + 1, row)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
