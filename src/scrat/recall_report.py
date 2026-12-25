"""Weekly recall report of the context trace. Read only: it changes nothing. Standard library only.

`scrat recall-report [--since YYYY-MM-DD]` reads the JSONL files of all devices in
logs/recall/ (no Docker, no database) and prints Markdown:
- per path: times given at start, times read, verdict counts, reads with no verdict, the last version, the
  freshness finding (the last `scrat freshness` run) and the days since the last commit;
- four lists: fix first, remove from the start context, review in the start context (low read-through), add.
  Fix first shows the last reason. A path leaves it when the owner accepted or edited a fix after its last stale or
  wrong verdict (the quality log, `scrat hook fix`); a fix that waits for the owner, or that the owner rejected,
  shows on its line;
- the search→read rate: the searches whose top hits the session read later.
The owner decides each fix.
"""
from collections import Counter, defaultdict
from datetime import date, timedelta
import json
import os
from pathlib import Path

from . import freshness
from . import repo_map

DEFAULT_DAYS = 7
REMOVE_GIVEN = 10           # given at start this many times or more ...
ADD_MENTIONS = 2            # a missing topic with this many mentions or more
REVIEW_SESSIONS = 10        # a start note given in this many sessions or more ...
REVIEW_READ_THROUGH = 0.10  # ... and read in this part of them or less: review it in the start context
VERDICTS = ("ok", "stale", "wrong", "unused")
MEMORY = "memory"
FIX_NOTE = {"waiting": "fixed, waiting for the owner", "rejected": "the owner rejected the fix"}


def log_dir():
    return Path(os.environ.get("SCRAT_LOG_DIR") or repo_map.ROOT / "logs" / "recall")


def quality_dir():
    """logs/quality/, next to logs/recall/: the quality log of the fix steps (DEVICE/YYYY.jsonl)."""
    return log_dir().parent / "quality"


def rows(folder, since):
    for file in sorted(folder.glob("*/*.jsonl")):
        if file.stem < since.isoformat()[:len(file.stem)]:      # YYYY-MM files, or YYYY for the quality log
            continue
        with open(file, encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and str(row.get("time", ""))[:10] >= since.isoformat():
                    yield row


class Stats:
    def __init__(self):
        self.paths = defaultdict(lambda: {"given": 0, "read": 0, "verdicts": Counter(), "version": None, "time": "",
                                          "bad": "", "reason": ""})
        self.reads, self.judged = set(), set()
        self.missing, self.missing_text = Counter(), {}
        self.devices, self.sessions, self.via, self.searches = Counter(), set(), Counter(), 0
        self.timeline = defaultdict(list)          # session: [(time, event, paths)] of starts, reads and searches

    def seen(self, key, version, time):
        entry = self.paths[key]
        if version and time >= entry["time"]:
            entry["version"], entry["time"] = version, time
        return entry

    def add(self, row):
        event, session, time = row.get("event"), row.get("session"), str(row.get("time", ""))
        self.devices[row.get("device")] += 1
        self.sessions.add(session)
        if event in ("start", "read", "search"):
            paths = (row.get("notes") or [] if event == "start" else row.get("paths") or [] if event == "search"
                     else [row["path"]] if row.get("repo") == MEMORY and row.get("path") else [])
            self.timeline[session].append((time, event, paths))
        if event == "start":
            versions = row.get("versions") or {}
            for path in row.get("notes") or []:
                self.seen((MEMORY, path), versions.get(path), time)["given"] += 1
        elif event == "read" and row.get("path"):
            key = (row.get("repo"), row["path"])
            self.seen(key, row.get("version"), time)["read"] += 1
            self.reads.add((session, key))
            self.via[row.get("via")] += 1
        elif event == "search":
            self.searches += 1
        elif event == "verdict" and row.get("verdict") == "missing":
            topic = " ".join(str(row.get("reason") or "").lower().split())
            self.missing[topic] += 1
            self.missing_text.setdefault(topic, str(row.get("reason")))
        elif event == "verdict" and row.get("path"):
            key = (row.get("repo"), row["path"])
            entry = self.seen(key, row.get("version"), time)
            entry["verdicts"][row.get("verdict")] += 1
            if row.get("verdict") in ("stale", "wrong") and time >= entry["bad"]:
                entry["bad"], entry["reason"] = time, str(row.get("reason") or "")
            self.judged.add((session, key))

    def read_through(self):
        """{path: (sessions that were given the note at start, sessions of those that read it)}."""
        out = defaultdict(lambda: [0, 0])
        for rows in self.timeline.values():
            given = {p for _, event, paths in rows if event == "start" for p in paths}
            read = {p for _, event, paths in rows if event == "read" for p in paths}
            for path in given:
                out[path][0] += 1
                out[path][1] += path in read
        return {path: tuple(counts) for path, counts in out.items()}

    def search_reads(self):
        """(searches, searches whose top hits the session read later)."""
        total = hit = 0
        for rows in self.timeline.values():
            rows = sorted(rows, key=lambda r: r[0])
            for index, (time, event, paths) in enumerate(rows):
                if event == "search":
                    total += 1
                    later = {p for _, e, ps in rows[index + 1:] if e == "read" for p in ps}
                    hit += bool(set(paths) & later)
        return total, hit

    def no_verdict(self):
        out = Counter()
        for session, key in self.reads:
            if (session, key) not in self.judged:
                out[key] += 1
        return out


def change_days(key, cfg, ages, repos, today):
    repo, path = key
    if repo == MEMORY:
        return ages.get(path)
    root = Path(cfg.get("work_root", Path.home())).expanduser() / cfg.get("docs", {}).get(repo, "")
    if repo not in cfg.get("docs", {}) or not root.is_dir():
        return None
    last = repos.last_commit(root, path)
    return (today - date.fromisoformat(last)).days if last else None


def fresh_cell(key, notes):
    if key[0] != MEMORY or key[1] not in notes:
        return ""
    result = notes[key[1]]
    return f"{len(result['findings'])} findings" if result.get("findings") else (
        "not checked" if result.get("not_checked") else "ok")


def fix_steps(folder=None):
    """{(repo, path): [(time, step)]} of the quality log, oldest first. All of it: the log is small."""
    out = defaultdict(list)
    for row in rows(folder or quality_dir(), date(2000, 1, 1)):
        if row.get("event") == "fix" and row.get("path"):
            out[(row.get("repo"), row["path"])].append((str(row.get("time", "")), row.get("step")))
    return {key: sorted(steps) for key, steps in out.items()}


def fix_state(steps, bad):
    """'done', 'waiting', 'rejected' or None: the fix steps after the last stale or wrong verdict (time `bad`)."""
    after = [step for time, step in steps if time >= bad]
    if not after:
        return None
    last_decision = next((s for s in reversed(after) if s != "fixed"), None)
    if after[-1] == "fixed":
        return "waiting"
    return "done" if last_decision in ("accepted", "edited", "trimmed", "kept", "retired") else "rejected"


def run(cfg, since=None, today=None):
    today = today or date.today()
    since = since or today - timedelta(days=DEFAULT_DAYS)
    stats = Stats()
    for row in rows(log_dir(), since):
        stats.add(row)
    fresh = freshness.load_state()
    notes = fresh.get("notes", {})
    ages, repos, unjudged = freshness.note_ages(today), freshness.Repos(cfg), stats.no_verdict()
    through, (searched, search_hit) = stats.read_through(), stats.search_reads()
    for path, result in notes.items():                   # a freshness finding of a note that no session used
        if result.get("findings"):
            stats.paths[(MEMORY, path)]
    lines = [f"# Recall report, {since.isoformat()} to {today.isoformat()}", "",
             f"Devices: {', '.join(f'{d} ({n} events)' for d, n in sorted(stats.devices.items())) or 'none'}. "
             f"Sessions: {len(stats.sessions)}. Searches: {stats.searches}. Reads: "
             f"{sum(stats.via.values())} ({stats.via['bm']} with bm_read, {stats.via['file']} as files). "
             f"Freshness check: {str(fresh.get('time', 'not run on this device'))[:10]}. Search→read: {search_hit} of "
             f"{searched} searches had a top hit read later"
             + (f" ({round(100 * search_hit / searched)}%)." if searched else "."), ""]
    fix, remove, steps = [], [], fix_steps()
    for key, entry in sorted(stats.paths.items(), key=lambda item: (item[0][0] or "", item[0][1])):
        verdicts, finding = entry["verdicts"], notes.get(key[1], {}).get("findings") if key[0] == MEMORY else None
        why = [f"{verdicts[v]} {v}" for v in ("stale", "wrong") if verdicts[v]]
        state = fix_state(steps.get(key, []), entry["bad"]) if why else None
        if state == "done":
            why = []
        elif why:
            why[-1] += f" (last: {entry['reason'][:120]})" if entry["reason"] else ""
            why += [FIX_NOTE[state]] if state in FIX_NOTE else []
        if finding:
            why.append("freshness: " + "; ".join(finding)[:200])
        if why:
            fix.append(f"- {key[1]} ({key[0]}): {', '.join(why)}")
        judged = sum(verdicts[v] for v in VERDICTS)
        if entry["given"] >= REMOVE_GIVEN and judged and verdicts["unused"] * 2 > judged:
            remove.append(f"- {key[1]}: given {entry['given']} times, unused in {verdicts['unused']} of {judged} verdicts")
    add = [f"- {stats.missing_text[t]} ({n} mentions)" for t, n in stats.missing.most_common() if n >= ADD_MENTIONS]
    review = [f"- {path}: given in {given} sessions, read in {read} ({round(100 * read / given)}%)"
              for path, (given, read) in sorted(through.items())
              if given >= REVIEW_SESSIONS and read / given <= REVIEW_READ_THROUGH]
    for title, items in (("Fix first", fix), ("Remove from the start context", remove),
                         ("Review in the start context (low read-through)", review), ("Add", add)):
        lines += [f"## {title}", ""] + (items or ["None."]) + [""]
    lines += ["## All paths", "", "| Repo | Path | Given | Read | Read-through | ok | stale | wrong | unused | No verdict "
              "| Version | Freshness | Days since change |", "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: "
              "| ---: | --- | --- | ---: |"]
    ranked = sorted(stats.paths.items(), key=lambda item: (-(item[1]["given"] + item[1]["read"]), item[0][1]))
    for key, entry in ranked:
        days = change_days(key, cfg, ages, repos, today)
        counts = " | ".join(str(entry["verdicts"][v]) for v in VERDICTS)
        given, read = through.get(key[1], (0, 0)) if key[0] == MEMORY else (0, 0)
        cell = f"{read}/{given}" if given else ""
        lines.append(f"| {key[0]} | {key[1]} | {entry['given']} | {entry['read']} | {cell} | {counts} | {unjudged[key]} | "
                     f"{entry['version'] or ''} | {fresh_cell(key, notes)} | {'' if days is None else days} |")
    return "\n".join(lines)
