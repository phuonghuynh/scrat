"""`scrat check-links [docs dir ...]`: check the links of Markdown docs repos. Read only. Standard library only.

With no argument it checks every repo of the [docs] table of the config (a path under work_root). Exit code 1 when a
link is broken or a decision record is not in order.

Checks, in .md and .html files (not .git, not node_modules):
- relative links ](x.md) and href="x" must point to an existing file or folder;
- a site-root link ](/x) is an error: there is no docs site, use a relative .md link;
- github.com/<owner>/<docs repo>/blob|tree/<branch>/<path>, for a docs repo of the [docs] table, must exist in its
  local checkout. The table key is the repo name; the owner is not checked.
Anchors (#...) and links inside inline code (`...`) are not checked.
Decision records (explanation/<area>/NNNN-name.md, area architecture, technical, ui or security):
- each record has a Status line in its first 10 lines: Accepted YYYY-MM-DD, Superseded by NNNN, YYYY-MM-DD,
  or Retired YYYY-MM-DD;
- explanation/<area>/index.md exists and links each record of its folder.
The freshness check (freshness.py) uses bad_links().
"""
import os
from pathlib import Path
import re
import sys
import urllib.parse

LINK = re.compile(r"\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)|href=\"([^\"]+)\"")
GH = re.compile(r"github\.com/([\w-]+)/([\w-]+)/(?:blob|tree)/[\w.-]+/([^)#\s\"]+)")
SKIP = {".git", "node_modules", ".ignoreme", ".venv", "__pycache__"}
CODE = re.compile(r"`[^`]*`")
EXTERNAL = re.compile(r"^(https?:|mailto:|tel:|#|data:|javascript:)")
AREAS = ("architecture", "technical", "ui", "security")
RECORD = re.compile(r"^\d{4}-[^/\\]+\.md$")
STATUS = re.compile(r"^Status: (?:Accepted \d{4}-\d{2}-\d{2}|Superseded by \d{4}, \d{4}-\d{2}-\d{2}|"
                    r"Retired \d{4}-\d{2}-\d{2})\b")
_repos = None


def docs_repos():
    """GitHub repo -> its local checkout, from the [docs] table of the config. The key is owner/name in lower case
    for a row that names its repo, else the name."""
    from . import repo_map
    try:
        merged, _ = repo_map.load_maps()
    except (OSError, ValueError):
        return {}
    work = Path(merged.get("work_root", Path.home())).expanduser()
    named = merged.get("docs_repos", {})
    return {named[name].lower() if name in named else name: str(work / rel)
            for name, rel in merged.get("docs", {}).items()}


def repos():
    """docs_repos(), read once."""
    global _repos
    if _repos is None:
        _repos = docs_repos()
    return _repos


def exists(path):
    return os.path.exists(path) or os.path.exists(path + ".md")


def bad_links(path):
    """[(line number, target, kind, docs repo)] of the broken links of one file. kind: relative, site-root, github."""
    bad, folder, known = [], os.path.dirname(path), repos()
    with open(path, encoding="utf-8", errors="replace") as fh:
        for no, line in enumerate(fh, 1):
            line = CODE.sub("``", line)          # a link inside inline code is an example, not a link
            for m in LINK.finditer(line):
                t = m.group(1) or m.group(2)
                if EXTERNAL.match(t):
                    continue
                t = urllib.parse.unquote(t.split("#")[0].split("?")[0])
                if not t:
                    continue
                if t.startswith("/"):
                    bad.append((no, t, "site-root", None))
                elif not exists(os.path.normpath(os.path.join(folder, t))):
                    bad.append((no, t, "relative", None))
            for m in GH.finditer(line):
                owner, repo, p = m.groups()
                key = next((k for k in (f"{owner}/{repo}".lower(), repo) if k in known), None)
                if key and not exists(os.path.join(known[key], p)):
                    bad.append((no, f"{repo}/{p}", "github", key))
    return bad


def record_problems(dp, fns):
    """The decision records of explanation/<area>/: a Status line each, and the area index lists each one."""
    folder = Path(dp)
    records = sorted(fn for fn in fns if RECORD.match(fn))
    if folder.name not in AREAS or folder.parent.name != "explanation" or not records:
        return []
    index, bad, listed = folder / "index.md", [], set()
    if index.is_file():
        text = CODE.sub("``", index.read_text(encoding="utf-8", errors="replace"))
        listed = {urllib.parse.unquote((m.group(1) or m.group(2)).split("#")[0]).removeprefix("./")
                  for m in LINK.finditer(text)}
    else:
        bad.append(f"{index}  (missing: the list of the {len(records)} records of this area)")
    for fn in records:
        with open(folder / fn, encoding="utf-8", errors="replace") as fh:
            head = [next(fh, "") for _ in range(10)]
        if not any(STATUS.match(line) for line in head):
            bad.append(f"{folder / fn}  (no Status line: Accepted YYYY-MM-DD, Superseded by NNNN, YYYY-MM-DD, "
                       "or Retired YYYY-MM-DD)")
        if index.is_file() and fn not in listed:
            bad.append(f"{index}  (does not list the record {fn})")
    return bad


def check(root):
    bad = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP]
        bad += record_problems(dp, fns)
        for fn in fns:
            if not fn.endswith((".md", ".html")):
                continue
            path = os.path.join(dp, fn)
            for no, t, kind, _ in bad_links(path):
                if kind == "site-root":
                    bad.append(f"{path}:{no} -> {t}  (site-root link; use a relative .md link)")
                elif kind == "github":
                    bad.append(f"{path}:{no} -> GitHub {t}")
                else:
                    bad.append(f"{path}:{no} -> {t}")
    return bad


def main(folders=()):
    """Print the report. Returns the exit code: 1 when a link is broken."""
    roots = [os.path.abspath(f) for f in folders] or list(repos().values())
    if not roots:
        print("The config has no [docs] table: give the docs folders as arguments.", file=sys.stderr)
        return 2
    total = 0
    for r in roots:
        if not os.path.isdir(r):
            print(f"SKIP {r} (not found)")
            continue
        bad = check(r)
        total += len(bad)
        print(f"{r}: {len(bad)} broken")
        for b in bad:
            print("  " + b)
    return 1 if total else 0
