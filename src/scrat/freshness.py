"""Freshness check of the memory notes. Read only. Standard library only.

`scrat freshness [--repo KEY]` checks each note in knowledge/ (knowledge/tasks/ excepted):
1. Links: the link check of `scrat check-links` (check_links.py). A link to a docs repo with no checkout on this
   device is not checked.
2. Code paths in backticks, such as `apps/api/src/main.ts`: the file or folder must exist in a checkout of the
   note's repos: the repo of a note under repos/HOST/OWNER/REPO/, and the repos of its GitHub links. A path also
   counts as found when a tracked file ends with it, or when it is a file of the notes repo or a note. A path
   GROUP/REPO/... is a path under work_root. A folder path is checked only when its first folder is a folder of
   the repo (else it is likely an S3 prefix or a URL path). A note with code paths and no checkout: "not checked".
3. Dates: a note with "State on YYYY-MM-DD" or "checked YYYY-MM-DD" is a finding when a page that it links to has
   a commit after the latest such date.
The result goes to the state folder: paths and findings only, no note text. The start hook reads that file only,
with no git process (start_line). The exit code is 0: it is a report, not a gate.
"""
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import subprocess
import urllib.parse

from . import check_links
from . import repo_map

SKIP = ("tasks/",)
TICKED = re.compile(r"`([^`\s]+)`")
PATHLIKE = re.compile(r"^[\w.@-]+(?:/[\w.@()\[\]+-]+)+/?$")
PLACEHOLDER = re.compile(r"[*<>{}]|YYYY|NNNN|xxxx|\.\.\.|…")
DOMAIN = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|dev|app|vn|ai)$", re.I)
EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,8}$")
STATE_DATE = re.compile(r"\b(?:State on|checked)\s+(\d{4}-\d{2}-\d{2})", re.I)
GH_LINK = re.compile(r"github\.com/([\w.-]+)/([\w.-]+)/(?:blob|tree)/[\w.-]+/([^)#\s\"'`>]+)")
SHOWN = 5


def state_file():
    base = os.environ.get("SCRAT_STATE_DIR")                 # tests: a temp folder
    folder = Path(base) / "recall" if base else Path.home() / ".claude" / "state" / "recall"
    return folder / "freshness.json"


def load_state():
    try:
        return json.loads(state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def start_line(key, hubs):
    """One line for the start hook with the notes of the repo that the last check found. No git process."""
    state = load_state()
    mine = [p for p, r in sorted(state.get("notes", {}).items())
            if r.get("findings") and (p in hubs or p.startswith(f"repos/{key}/"))]
    if not mine:
        return ""
    more = f" and {len(mine) - 3} more" if len(mine) > 3 else ""
    count = "1 note" if len(mine) == 1 else f"{len(mine)} notes"
    return (f"{count} of this repo may be stale (freshness check of {str(state.get('time'))[:10]}): "
            f"{', '.join(mine[:3])}{more}. Check against the code and docs before you use it.")


def git(root, *args):
    try:
        out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


class Repos:
    """The checkouts of this device, with caches: remote keys, tracked files, commit dates."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.work = Path(cfg.get("work_root", Path.home())).expanduser()
        self.docs = {name: self.work / rel for name, rel in cfg.get("docs", {}).items()}
        self._source, self._index, self._dates = {}, {}, {}

    def source(self, key):
        """The checkout of host/owner/repo on this device, or None."""
        key = key.lower()
        if key not in self._source:
            name = key.rsplit("/", 1)[-1]
            places = [self.work / group / name for group in self.cfg.get("groups", {})]
            places += [self.work / rel for rel in self.cfg.get("repos", {}) if rel.rsplit("/", 1)[-1] == name]
            self._source[key] = next((p for p in places if (p / ".git").exists() and repo_map.remote_key(p) == key),
                                     None)
        return self._source[key]

    def index(self, root):
        """(files by name, folders by name) of the tracked files of a checkout."""
        if root not in self._index:
            files, folders = {}, {}
            for line in (git(root, "ls-files") or "").splitlines():
                parts = line.split("/")
                files.setdefault(parts[-1], []).append(line)
                for depth in range(1, len(parts)):
                    folders.setdefault(parts[depth - 1], set()).add("/".join(parts[:depth]))
            self._index[root] = (files, folders)
        return self._index[root]

    def found(self, root, path):
        bare = path.rstrip("/")
        if (root / bare).exists():
            return True
        files, folders = self.index(root)
        name = bare.rsplit("/", 1)[-1]
        pool = folders.get(name, ()) if path.endswith("/") else files.get(name, ()) or folders.get(name, ())
        return any(p == bare or p.endswith("/" + bare) for p in pool)

    def last_commit(self, root, rel):
        if (root, rel) not in self._dates:
            self._dates[(root, rel)] = (git(root, "log", "-1", "--format=%cs", "--", rel) or "").strip() or None
        return self._dates[(root, rel)]


def code_paths(text):
    out = []
    for raw in TICKED.findall(text):
        path = raw.rstrip(".,:;")
        if (PLACEHOLDER.search(path) or "://" in path or not PATHLIKE.match(path)
                or DOMAIN.match(path.split("/")[0]) or path.startswith(("./", "../"))):
            continue
        if not path.endswith("/") and not EXTENSION.search(path.rsplit("/", 1)[-1]):
            continue
        if path not in out:
            out.append(path)
    return out


def note_roots(rel, text, repos):
    """(checkouts for the code paths, [(docs checkout, docs key, page)] for the date check)."""
    roots, pages = [], []
    named = re.match(r"repos/([^/]+/[^/]+/[^/]+)/", rel)
    source = repos.source(named.group(1)) if named else None
    if source:
        roots.append(source)
        roots += [d for d in repos.docs.values() if d.is_dir() and d != source and d.is_relative_to(source)]
    for owner, name, page in GH_LINK.findall(text):
        page = urllib.parse.unquote(page)
        key = repo_map.docs_key(repos.cfg, owner, name)
        if key:                                                     # a docs repo of the [docs] table
            root = repos.docs[key]
            if root.is_dir():
                roots.append(root)
                pages.append((root, key, page))
                if root.name == "docs" and (root.parent / ".git").exists():
                    roots.append(root.parent)                       # the source repo of a nested docs repo
        else:
            other = repos.source(f"github.com/{owner}/{name}")
            if other:
                roots.append(other)
    return list(dict.fromkeys(roots)), pages


def link_check():
    return check_links


def note_ages(today):
    """{knowledge-relative path: days since its last commit}."""
    ages, day = {}, None
    for line in (git(repo_map.ROOT, "log", "--format=%x01%cs", "--name-only", "--", "knowledge") or "").splitlines():
        if line.startswith("\x01"):
            day = date.fromisoformat(line[1:])
        elif line.startswith("knowledge/") and day:
            ages.setdefault(line.removeprefix("knowledge/"), (today - day).days)
    return ages


def repo_notes(key, cfg):
    """The notes of a repo: its folder under repos/, the notes that its index note links, and its org hub."""
    folder = repo_map.KNOWLEDGE / "repos" / key
    notes = {p.relative_to(repo_map.KNOWLEDGE).as_posix() for p in folder.rglob("*.md")} if folder.is_dir() else set()
    index = folder / "index.md"
    notes |= set(repo_map.linked_notes(index)) if index.is_file() else set()
    org = cfg.get("remotes", {}).get("/".join(key.split("/")[:2]))
    hub = cfg.get("orgs", {}).get(org or "", {}).get("hub")
    return notes | ({hub} if hub else set())


def path_state(path, roots, repos):
    """found, missing or skip (no checkout, or a folder path that is likely not a repo path, such as an S3 prefix)."""
    parts, bare = path.split("/"), path.rstrip("/")
    if parts[0] in repos.cfg.get("groups", {}) and len(parts) > 2:  # GROUP/REPO/... under work_root
        if not (repos.work / parts[0] / parts[1]).exists():
            return "skip"
        return "found" if (repos.work / bare).exists() else "missing"
    if (repo_map.ROOT / bare).exists() or (repo_map.KNOWLEDGE / bare).exists():
        return "found"                                               # a file of the notes repo, or a note
    if not roots or (path.endswith("/") and not any(parts[0] in repos.index(r)[1] for r in roots)):
        return "skip"
    return "found" if any(repos.found(r, path) for r in roots) else "missing"


def check_note(rel, file, repos, links):
    """(findings, not checked) of a note: rel is its path under knowledge/, file the file to read."""
    text, findings = Path(file).read_text(encoding="utf-8", errors="replace"), []
    for no, target, kind, docs_repo in links.bad_links(str(file)):
        if kind == "github" and not Path(links.repos().get(docs_repo, "")).is_dir():
            continue                                                 # no checkout here: not checked
        findings.append(f"broken link, line {no}: {target}")
    roots, pages = note_roots(rel, text, repos)
    paths = code_paths(text)
    missing = [p for p in paths if path_state(p, roots, repos) == "missing"]
    if missing:
        more = f" and {len(missing) - SHOWN} more" if len(missing) > SHOWN else ""
        findings.append("code path not found: " + ", ".join(f"`{p}`" for p in missing[:SHOWN]) + more)
    stamps = STATE_DATE.findall(text)
    if stamps:
        stamp = max(stamps)
        changed = []
        for root, name, page in dict.fromkeys(pages):
            last = repos.last_commit(root, page)
            if last and last > stamp:
                changed.append(f"{name}/{page} ({last})")
        if changed:
            more = f" and {len(changed) - SHOWN} more" if len(changed) > SHOWN else ""
            findings.append(f"linked pages changed after the note date {stamp}: " + ", ".join(changed[:SHOWN]) + more)
    return findings, bool(paths and not roots)


def run(cfg, repo=None, today=None):
    """Check the notes, write the state file, return (results, the Markdown report)."""
    today = today or date.today()
    repos, links, ages = Repos(cfg), link_check(), note_ages(today)
    wanted = repo_notes(repo.lower(), cfg) if repo else None
    results = {}
    for file in sorted(repo_map.KNOWLEDGE.rglob("*.md")):
        rel = file.relative_to(repo_map.KNOWLEDGE).as_posix()
        if rel.startswith(SKIP) or (wanted is not None and rel not in wanted):
            continue
        findings, unchecked = check_note(rel, file, repos, links)
        results[rel] = {"findings": findings, "not_checked": unchecked, "age": ages.get(rel)}
    state = load_state() if repo else {}
    state = {"time": datetime.now().astimezone().isoformat(timespec="seconds"),
             "notes": {**state.get("notes", {}), **results}}
    state_file().parent.mkdir(parents=True, exist_ok=True)
    state_file().write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    return results, report(results, repo, today)


def report(results, repo, today):
    found = {p: r for p, r in results.items() if r["findings"]}
    lines = [f"# Freshness check, {today.isoformat()}" + (f", repo {repo}" if repo else ""), "",
             f"Checked {len(results)} notes: {len(found)} with findings. The owner decides each fix.", ""]
    if found:
        lines += ["| Note | Finding | Age (days) |", "| --- | --- | --- |"]
        for path, result in found.items():
            age = "" if result["age"] is None else str(result["age"])
            for finding in result["findings"]:
                lines.append(f"| {path} | {finding.replace('|', '/')} | {age} |")
    unchecked = [p for p, r in results.items() if r["not_checked"]]
    if unchecked:
        lines += ["", f"Code paths not checked (no checkout on this device): {len(unchecked)} notes: "
                  + ", ".join(unchecked[:10]) + (" …" if len(unchecked) > 10 else "")]
    return "\n".join(lines)
