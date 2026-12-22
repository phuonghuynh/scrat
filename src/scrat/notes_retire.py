"""`scrat notes retire-plan`: the notes that are likely outdated (owner request, 2026-12-22; scrat-docs proposal
202612221630-notes-retire, P1). Read only. Standard library only.

The kinds of a candidate:
- finding: a finding of the last `scrat freshness` run of this device (its state file);
- verdict: a last verdict stale or wrong, with no accepted or edited fix after it (the recall and quality logs);
- retired repo: a note under repos/KEY/ of a repo that `[notes] retired` of scrat.toml names (D4, D8);
- gone proposal: the note names a proposal (a folder such as 202612221630-name, or a file 2026-10-25-name.md) that
  no proposals/ folder of this device has (the docs repos of the [docs] table, and docs/proposals/ of each checkout
  one or two levels under work_root). A note that links a docs repo with no checkout here is not checked, because
  the proposal may be there. The generated Proposals block is not read;
- status: the latest "As of DATE" or "State on DATE" of the note is older than 60 days (D5);
- unread: not linked from an index note, and no read or start in 90 days; off until the recall log covers 90 days.
A "kept" step of the owner in the quality log (P3) silences a candidate while the note keeps the version of that
step and, when the row has one, the evidence keeps its hash (D9).
The plan prints paths, kinds, dates and counts: no note text (record security/0001). A design hub note (an index
note links it, and it has a "## Summary") is marked: the retire step refuses it until a new hub replaces it.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
import hashlib
from pathlib import Path
import re

from . import designs
from . import freshness
from . import notes_build
from . import reads
from . import recall_report

STATUS_DAYS = 60
UNREAD_DAYS = 90
STATUS = re.compile(r"(?i)\b(?:as of|state on)\s+(\d{4}-\d{2}-\d{2})\b")
PROPOSAL = re.compile(r"\b(20\d{10}-[a-z0-9][a-z0-9-]*[a-z0-9])\b|\b(20\d{2}-\d{2}-\d{2}-[a-z0-9][a-z0-9-]*[a-z0-9])\.md\b")
LINK = re.compile(r"`bm_read` in `main`: `([^`]+)`")
ACTION = {"retired repo": "retire", "status": "retire or trim", "gone proposal": "trim", "unread": "retire or keep",
          "finding": "fix", "verdict": "fix"}
ORDER = ("retired repo", "status", "gone proposal", "unread", "verdict", "finding")
EVIDENCE = 160


@dataclass
class Candidate:
    path: str                                       # knowledge-relative
    kinds: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    hub: bool = False

    def add(self, kind, evidence):
        self.kinds.append(kind)
        self.evidence.append(evidence)

    def action(self):
        return ACTION[next(k for k in ORDER if k in self.kinds)]

    def fingerprint(self):
        return hashlib.sha1("\n".join(sorted(self.evidence)).encode()).hexdigest()[:12]


def clip(text, limit=EVIDENCE):
    text = " ".join(str(text).replace("|", "/").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def notes(home):
    """{knowledge-relative path: text} of the notes, the task copies not counted."""
    knowledge = Path(home) / "knowledge"
    out = {}
    for file in sorted(knowledge.rglob("*.md")):
        rel = file.relative_to(knowledge).as_posix()
        if not rel.startswith(freshness.SKIP):
            out[rel] = file.read_text(encoding="utf-8", errors="replace")
    return out


def proposal_names(text):
    """The proposal names that a note names, outside the generated Proposals block."""
    text = notes_build.BLOCK.sub("", text)
    return {a or b for a, b in PROPOSAL.findall(text)}


def known_proposals(cfg):
    """The names in each proposals/ folder of this device: folders, and files with no .md. One listing a folder."""
    work = Path(cfg.get("work_root", Path.home())).expanduser()
    roots = [board.parent if board else folder / "proposals" for _, folder, board in designs.boards(cfg, work)]
    roots += [*work.glob("*/docs/proposals"), *work.glob("*/*/docs/proposals")]
    names = set()
    for root in roots:
        try:
            names |= {p.name.removesuffix(".md") for p in root.iterdir()}
        except OSError:
            continue
    return names


def unchecked_docs(text, cfg):
    """True when the note links a docs repo (a repo named *-docs) that has no checkout in the [docs] table."""
    docs = set(cfg.get("docs", {}))
    return any(repo.endswith("-docs") and repo not in docs for _, repo, _ in freshness.GH_LINK.findall(text))


def retired_keys(cfg):
    return {str(k).lower().strip("/") for k in (cfg.get("notes") or {}).get("retired", [])}


def linked(texts):
    """The notes that an index note links, and the hub notes among them (a "## Summary")."""
    out = set()
    for rel, text in texts.items():
        if rel.endswith("/index.md"):
            out |= set(LINK.findall(text))
    hubs = {p for p in out if re.search(r"^## Summary\s*$", texts.get(p, ""), re.M)}
    return out, hubs


def log_stats(today):
    """(Stats of every recall log row, the first day of the log, the paths read or given at start in 90 days)."""
    stats, first, recent = recall_report.Stats(), None, set()
    since = (today - timedelta(days=UNREAD_DAYS)).isoformat()
    for row in recall_report.rows(recall_report.log_dir(), date(2000, 1, 1)):
        stats.add(row)
        day = str(row.get("time", ""))[:10]
        first = day if first is None or (day and day < first) else first
        if day >= since:
            if row.get("event") == "start":
                recent |= set(row.get("notes") or [])
            elif row.get("event") == "read" and row.get("repo") == recall_report.MEMORY:
                recent.add(row.get("path"))
    return stats, first, recent


def kept_rows():
    """{path: the last kept row of the quality log} (P3 writes them)."""
    out = {}
    for row in recall_report.rows(recall_report.quality_dir(), date(2000, 1, 1)):
        if row.get("event") == "fix" and row.get("step") == "kept" and row.get("repo") == recall_report.MEMORY:
            out[row.get("path")] = row
    return out


def plan(cfg, home, today=None):
    """([Candidate], the first day of the recall log or None, the number of notes)."""
    today = today or date.today()
    texts = notes(home)
    found, hubs = linked(texts)
    stats, first, recent = log_stats(today)
    steps, fresh = recall_report.fix_steps(), freshness.load_state().get("notes", {})
    proposals, retired = known_proposals(cfg), retired_keys(cfg)
    unread_on = first is not None and first <= (today - timedelta(days=UNREAD_DAYS)).isoformat()
    out = []
    for rel, text in texts.items():
        item = Candidate(rel, hub=rel in hubs)
        key = next((k for k in retired if rel.startswith(f"repos/{k}/")), None)
        if key:
            item.add("retired repo", f"[notes] retired names {key}")
        dates = sorted(STATUS.findall(text))
        if dates and (today - date.fromisoformat(dates[-1])).days > STATUS_DAYS:
            item.add("status", f"latest status date {dates[-1]} ({(today - date.fromisoformat(dates[-1])).days} days)")
        gone = [] if unchecked_docs(text, cfg) else sorted(n for n in proposal_names(text) if n not in proposals)
        if gone:
            item.add("gone proposal", "not in any proposals folder: " + ", ".join(gone))
        if (unread_on and rel not in recent and rel not in found and not rel.endswith(("/index.md", "/MEMORY.md"))):
            item.add("unread", f"no read and no start in {UNREAD_DAYS} days, no index link")
        entry = stats.paths.get((recall_report.MEMORY, rel))
        if entry:
            bad = [f"{entry['verdicts'][v]} {v}" for v in ("stale", "wrong") if entry["verdicts"][v]]
            if bad and recall_report.fix_state(steps.get((recall_report.MEMORY, rel), []), entry["bad"]) != "done":
                item.add("verdict", ", ".join(bad) + f", last {entry['bad'][:10]}")
        findings = (fresh.get(rel) or {}).get("findings")
        if findings:
            item.add("finding", "; ".join(findings))
        if item.kinds:
            out.append(item)
    kept = kept_rows()
    version = lambda rel: reads.version(Path(home) / "knowledge" / rel)
    out = [c for c in out if not (c.path in kept and kept[c.path].get("after") == version(c.path)
                                   and kept[c.path].get("evidence", c.fingerprint()) == c.fingerprint())]
    out.sort(key=lambda c: (ORDER.index(next(k for k in ORDER if k in c.kinds)), c.path))
    return out, first, len(texts)


def report(cfg, home, today=None):
    """The Markdown text of `scrat notes retire-plan`."""
    today = today or date.today()
    candidates, first, count = plan(cfg, home, today)
    if first is None:
        unread = "Unread: off (no recall log on this device)."
    elif first <= (today - timedelta(days=UNREAD_DAYS)).isoformat():
        unread = f"Unread: on (the recall log starts on {first})."
    else:
        until = date.fromisoformat(first) + timedelta(days=UNREAD_DAYS)
        unread = f"Unread: off until {until.isoformat()} (the recall log starts on {first})."
    lines = [f"# Retire plan, {today.isoformat()}", "",
             f"{count} notes checked: {len(candidates)} candidates. The owner decides each one (the skill "
             f"scrat-fix-notes): fix, trim, retire or keep. {unread}"]
    if not candidates:
        return "\n".join(lines + ["", "No candidate: the notes look current."])
    lines += ["", "| # | Note | Kinds | Evidence | Proposed |", "| --- | --- | --- | --- | --- |"]
    for n, c in enumerate(candidates, 1):
        hub = (" (design hub: a new hub first)" if "retire" in c.action() else " (design hub)") if c.hub else ""
        lines.append(f"| {n} | {c.path} | {', '.join(c.kinds)} | {clip('; '.join(c.evidence))} | {c.action()}{hub} |")
    counts = {k: sum(k in c.kinds for c in candidates) for k in ORDER}
    lines += ["", "Kinds: " + ", ".join(f"{k} {n}" for k, n in counts.items() if n) + "."]
    return "\n".join(lines)
