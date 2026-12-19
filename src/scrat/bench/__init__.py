"""`scrat bench b1`: the note search benchmark B1 on the sample corpus. Standard library only (Docker runs the rest).

1. Copies corpus/ (33 notes of the made-up org acme) into a new temp folder as its knowledge/.
2. Starts the search stack of scrat for that folder as its own Docker Compose project `scrat-bench`: another stack
   on the device, such as the one of the user's notes, is not touched. Indexes the notes.
3. Runs memory/search_runner.py in the container: one bm_search for each case of b1-cases.toml, as an agent calls it.
4. Numbers per case: recall_at_5 (the part of `must` in the top 5), reciprocal_rank (1 / rank of the first `must`
   note in the top 10, else 0) and search_ms. Per run: the means, and the median and 95th percentile of search_ms.
5. Stops the stack and deletes its volumes and the temp folder (--keep keeps them).
With --results FILE, one row goes to FILE (benchmarks/results.md of a kit checkout).
"""
from datetime import date, datetime
import json
import math
import platform
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import tempfile
import tomllib

from .. import __version__
from .. import memory

HERE = Path(__file__).resolve().parent
CORPUS = HERE / "corpus"
CASES = HERE / "b1-cases.toml"
RUNNER = memory.HERE / "search_runner.py"
PROJECT = "scrat-bench"
TOP = 5
MARK = "EVAL-RESULT "
ID = re.compile(r"[a-z0-9][a-z0-9-]{1,60}")
HEAD = """# Benchmark results

One row for each run of a benchmark. B1: `scrat bench b1`, note search on the sample corpus (see README.md).

| Date | Bench | Kit | Basic Memory | Model | Machine | Cases | recall@5 | MRR | Search median / p95 | First search | Note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
"""


def load_cases(path=CASES, notes=CORPUS, today=None):
    """The active cases (no `retired` date, or one after today). SystemExit with every problem of the file."""
    today = today or date.today()
    cases = tomllib.loads(Path(path).read_text(encoding="utf-8")).get("case", [])
    problems, seen = [], set()
    for n, case in enumerate(cases, 1):
        cid = case.get("id")
        where = f"case {n} ({cid})"
        if not isinstance(cid, str) or not ID.fullmatch(cid):
            problems.append(f"{where}: the id is lower-case letters, digits and -")
        elif cid in seen:
            problems.append(f"{where}: the id is used twice")
        seen.add(cid)
        if not str(case.get("request") or "").strip():
            problems.append(f"{where}: no request")
        for key in ("must", "good"):
            value = case.get(key, [] if key == "good" else None)
            if not isinstance(value, list) or not all(isinstance(p, str) and p.endswith(".md") for p in value) \
                    or (key == "must" and not value):
                problems.append(f"{where}: {key} is a list of note paths (.md)")
                continue
            problems += [f"{where}: no note {p} in the corpus" for p in value if not (Path(notes) / p).is_file()]
        if not isinstance(case.get("added"), date):
            problems.append(f"{where}: added is a date (YYYY-MM-DD)")
    if problems:
        raise SystemExit(f"{Path(path).name}:\n" + "\n".join(f"- {p}" for p in problems))
    return [c for c in cases if not (isinstance(c.get("retired"), date) and c["retired"] <= today)]


def script(cases):
    """The runner with its first line: the ids and requests only."""
    items = json.dumps([{"id": c["id"], "request": c["request"]} for c in cases], ensure_ascii=False)
    return f"CASES = __import__('json').loads({json.dumps(items)})\n" + RUNNER.read_text(encoding="utf-8")


def search(command, cases, run=subprocess.run):
    """The runner's answer: {basic_memory, model, first_ms, cases: [{id, paths, ms}]}."""
    done = run(command, input=script(cases), capture_output=True, text=True, encoding="utf-8")
    line = next((x for x in reversed((done.stdout or "").splitlines()) if x.startswith(MARK)), None)
    if done.returncode or not line:
        tail = "\n".join((done.stderr or done.stdout or "").strip().splitlines()[-6:])
        raise SystemExit(f"The search run failed:\n{tail}")
    return json.loads(line[len(MARK):])


def measure(cases, answer):
    by_id = {c["id"]: c for c in answer.get("cases", [])}
    rows = []
    for case in cases:
        hit = by_id.get(case["id"]) or {"paths": [], "ms": None}
        ranked, must = hit["paths"], case["must"]
        top = ranked[:TOP]
        rank = next((i for i, p in enumerate(ranked, 1) if p in must), None)
        rows.append({"id": case["id"], "recall_at_5": round(sum(p in top for p in must) / len(must), 3),
                     "reciprocal_rank": round(1 / rank, 3) if rank else 0.0, "search_ms": hit["ms"], "rank": rank,
                     "top": top, "missed": [p for p in must if p not in top]})
    return rows


def percentile(values, share):
    """Nearest rank."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def summary(rows):
    times = [r["search_ms"] for r in rows if r["search_ms"] is not None]
    mean = (lambda key: round(statistics.fmean(r[key] for r in rows), 3) if rows else 0.0)
    return {"cases": len(rows), "recall_at_5": mean("recall_at_5"), "mrr": mean("reciprocal_rank"),
            "median_ms": round(statistics.median(times), 1) if times else None,
            "p95_ms": percentile(times, 0.95) if times else None}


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


def report(total, rows, answer, meta):
    lines = [f"# B1 note search: {meta['time']}, scrat {meta['kit']}, Basic Memory {answer.get('basic_memory')}, "
             f"{answer.get('model')}, {meta['machine']}",
             f"{total['cases']} cases: recall@5 {total['recall_at_5']}, MRR {total['mrr']}, search median "
             f"{total['median_ms']} ms, p95 {total['p95_ms']} ms; first search {answer.get('first_ms')} ms."]
    misses = [r for r in rows if r["missed"] or r["rank"] != 1]
    lines.append(f"{len(rows) - len(misses)} cases with the must note first; the others:" if misses
                 else "Each case has its must note first.")
    for r in misses:
        missed = f"; missed: {', '.join(r['missed'])}" if r["missed"] else ""
        lines.append(f"- {r['id']}: recall@5 {r['recall_at_5']}, rank {r['rank'] or 'none'}; top 5: "
                     + (", ".join(r["top"]) or "nothing") + missed)
    return "\n".join(lines)


def record(path, total, answer, meta, note=""):
    """Append one row to the results file (made with its head the first time)."""
    path = Path(path)
    text = path.read_text(encoding="utf-8") if path.is_file() else HEAD
    clean = " ".join(str(note or "").replace("|", "/").split())
    row = (f"| {meta['time']} | B1 | {meta['kit']} | {answer.get('basic_memory')} | {answer.get('model')} | "
           f"{meta['machine']} | {total['cases']} | {total['recall_at_5']} | {total['mrr']} | "
           f"{total['median_ms']} / {total['p95_ms']} ms | {answer.get('first_ms')} ms | {clean} |\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + ("" if text.endswith("\n") else "\n") + row, encoding="utf-8")


def b1(results=None, note="", keep=False, dry_run=False, run=subprocess.run, which=shutil.which):
    """Run B1. Returns the report text."""
    cases = load_cases()
    if dry_run:
        return (f"B1: {len(cases)} cases on {len(list(CORPUS.rglob('*.md')))} notes. The run starts the Docker "
                f"Compose project {PROJECT} for a temp copy of the corpus, and removes it after.")
    if not which("docker"):
        raise SystemExit("B1 needs Docker: install it and start it (scrat doctor tools).")
    home = Path(tempfile.mkdtemp(prefix="scrat-bench-"))
    cfg = {"memory": {"compose_project": PROJECT}}
    try:
        shutil.copytree(CORPUS, home / "knowledge")
        memory.up(home, cfg, "none", run)
        answer = search(memory.exec_memory(home, cfg, "python", "-"), cases, run)
    finally:
        if keep:
            print(f"Kept: the folder {home} and the Docker Compose project {PROJECT}. Remove them with: "
                  f"docker compose -p {PROJECT} down -v")
        else:
            run([*memory.compose(home, cfg), "down", "-v"], capture_output=True)
            shutil.rmtree(home, ignore_errors=True)
    rows = measure(cases, answer)
    total = summary(rows)
    meta = {"time": datetime.now().strftime("%Y-%m-%d %H:%M"), "kit": kit_version(), "machine": machine()}
    if results:
        record(results, total, answer, meta, note)
    return report(total, rows, answer, meta)
