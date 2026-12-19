"""Search tests of the memory search (the memory quality loop).

`scrat eval [--note "why"] [--dry-run]`:
1. Reads eval/recall-cases.toml: the active cases (no `retired` date, or one after today), each checked.
2. Runs the search runner of the kit (memory/search_runner.py) in the memory container: one bm_search for each
   request, as an agent calls it.
3. Numbers per case: recall_at_5 (the part of `must` in the top 5), reciprocal_rank (1 / rank of the first `must`
   note in the top 10, else 0) and search_ms. Per run: the averages, and the median and 95th percentile of search_ms.
4. Unless --dry-run: one row in eval/results.md (git). With the Langfuse keys ([trace] credential), also Langfuse: the
   dataset `recall-cases` (one item per case), one experiment run named `YYYY-MM-DD HH:MM knowledge@<sha>` (the
   time keeps two runs of one day apart: the same name gives the same IDs), and one trace per case with 3 scores.
   The trace IDs of the run go to a state file: `trace clean` keeps the last 26 runs.
Langfuse v4 in events_only mode builds an experiment from span attributes (langfuse.experiment.*), as its Python SDK
sends them; it has no route that lists runs. Only requests, note paths and numbers go out: no note text.
"""
from datetime import date, datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import subprocess
import tomllib

from . import memory
from . import repo_map
from . import trace_export

ROOT = repo_map.ROOT                                     # the notes repo
CASES_FILE = ROOT / "eval" / "recall-cases.toml"
RESULTS_FILE = ROOT / "eval" / "results.md"
RUNNER = memory.HERE / "search_runner.py"
NOTES = ROOT / "knowledge"
DATASET = "recall-cases"
TOP = 5
MAX_ACTIVE = 100
MARK = "EVAL-RESULT "
ID = re.compile(r"[a-z0-9][a-z0-9-]{1,60}")
SCORES = {"recall_at_5": (0, 1, "The part of the must notes in the top 5 of bm_search"),
          "reciprocal_rank": (0, 1, "1 / rank of the first must note in the top 10, else 0"),
          "search_ms": (0, None, "Time of one bm_search in a warm server, ms")}
SCOPE = {"name": "scrat.recall-eval", "version": "1"}
RESULTS_HEAD = """# Search test results

One row for each run of `scrat eval` (the search tests of the memory quality loop). The cases are in
`recall-cases.toml`.

- recall@5: the part of the must notes in the top 5, the mean of all cases. MRR: the mean of 1 / rank of the first
  must note. Search: the median and 95th percentile of a bm_search in a warm server. First: the first search of a
  server, which loads the embedding model.
- Knowledge: the last commit of `knowledge/`; `+local` means changes that are not committed.
- Targets: recall@5 of 0.8 or more, search of 2 s or less.

| Date | Knowledge | Basic Memory | Cases | recall@5 | MRR | Search median / p95 | First search | Note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
"""


def load_cases(path=None, today=None):
    """(active cases, all cases). SystemExit with every problem when the file is wrong."""
    path, today = path or CASES_FILE, today or date.today()
    cases = tomllib.loads(path.read_text(encoding="utf-8")).get("case", [])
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
        if not isinstance(case.get("added"), date):
            problems.append(f"{where}: added is a date (YYYY-MM-DD)")
        if case.get("retired") is not None and not isinstance(case.get("retired"), date):
            problems.append(f"{where}: retired is a date (YYYY-MM-DD)")
    active = [c for c in cases if not (isinstance(c.get("retired"), date) and c["retired"] <= today)]
    for case in active:
        for note in case.get("must") or []:
            if isinstance(note, str) and not (NOTES / note).is_file():
                problems.append(f"{case.get('id')}: the must note {note} is not in knowledge/")
    if len(active) > MAX_ACTIVE:
        problems.append(f"{len(active)} active cases: at most {MAX_ACTIVE}. Retire some.")
    if problems:
        raise SystemExit(f"{path.name}:\n" + "\n".join(f"- {p}" for p in problems))
    return active, cases


def script(cases):
    """The runner with its first line: the requests only."""
    items = json.dumps([{"id": c["id"], "request": c["request"]} for c in cases], ensure_ascii=False)
    return f"CASES = __import__('json').loads({json.dumps(items)})\n" + RUNNER.read_text(encoding="utf-8")


def search(exec_cmd, cases):
    """The runner's answer: {basic_memory, first_ms, cases: [{id, paths, ms}]}."""
    done = subprocess.run(exec_cmd, input=script(cases), capture_output=True, text=True, encoding="utf-8")
    line = next((x for x in reversed(done.stdout.splitlines()) if x.startswith(MARK)), None)
    if done.returncode or not line:
        tail = "\n".join((done.stderr or done.stdout).strip().splitlines()[-6:])
        raise SystemExit(f"The search run failed (is the memory container up? scrat memory up):\n{tail}")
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


def knowledge_version():
    head = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%h", "--", "knowledge"],
                          capture_output=True, text=True).stdout.strip() or "none"
    local = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--", "knowledge"],
                           capture_output=True, text=True).stdout.strip()
    return head + ("+local" if local else "")


def report(run, total, rows, answer):
    lines = [f"# Search tests: {run}, Basic Memory {answer.get('basic_memory')}",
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


def record(run_day, knowledge, answer, total, note, path=None):
    """Append one row to eval/results.md (made with its head the first time)."""
    path = path or RESULTS_FILE
    text = path.read_text(encoding="utf-8") if path.is_file() else RESULTS_HEAD
    clean = " ".join(str(note or "").replace("|", "/").split())
    row = (f"| {run_day} | {knowledge} | {answer.get('basic_memory')} | {total['cases']} | {total['recall_at_5']} | "
           f"{total['mrr']} | {total['median_ms']} / {total['p95_ms']} ms | {answer.get('first_ms')} ms | {clean} |\n")
    path.write_text(text + ("" if text.endswith("\n") else "\n") + row, encoding="utf-8")


def runs_file():
    return trace_export.state_file().parent / "langfuse-eval-runs.json"


def load_runs():
    """{run name: {"time": ISO time, "traces": [trace IDs]}} of the runs in Langfuse."""
    try:
        runs = json.loads(runs_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return runs if isinstance(runs, dict) else {}


def save_runs(runs):
    runs_file().parent.mkdir(parents=True, exist_ok=True)
    runs_file().write_text(json.dumps(runs, indent=1), encoding="utf-8")


def experiment_id(project_id, dataset_id, run):
    """The stable experiment ID of the Langfuse server and SDK (same bytes as JS JSON.stringify)."""
    payload = json.dumps(["langfuse-experiment-v1", project_id, dataset_id, run], separators=(",", ":"),
                         ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def build(run, exp_id, dataset_id, cases, rows, meta, now):
    """(spans, scores, trace IDs) of one run: per case a trace with the spans experiment-item-run and -task."""
    attr, hex_id = trace_export.attr, trace_export.hex_id
    spans, scores, traces = [], [], []
    base = int(now.timestamp()) * 1_000_000_000
    stamp = now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    for index, (case, row) in enumerate(zip(cases, rows)):
        tid = hex_id(f"eval:{run}:{case['id']}", 32)
        root, task = hex_id(f"eval-root:{run}:{case['id']}", 16), hex_id(f"eval-task:{run}:{case['id']}", 16)
        start = base + index * 1_000_000
        end = start + int((row["search_ms"] or 0) * 1_000_000)
        same = [attr("langfuse.environment", "sdk-experiment"), attr("langfuse.experiment.id", exp_id),
                attr("langfuse.experiment.name", run), attr("langfuse.experiment.metadata", meta),
                attr("langfuse.experiment.dataset.id", dataset_id), attr("langfuse.experiment.item.id", case["id"]),
                attr("langfuse.experiment.item.metadata", {"project": case.get("project")}),
                attr("langfuse.experiment.item.root_observation_id", task),
                attr("langfuse.experiment.item.expected_output", {"must": case["must"], "good": case.get("good", [])}),
                attr("langfuse.observation.type", "span"),
                attr("langfuse.observation.input", {"request": case["request"]}),
                attr("langfuse.observation.output", {"top": row["top"], "rank": row["rank"]})]
        spans.append(trace_export.span(tid, root, None, "experiment-item-run", str(start), str(end), same))
        spans.append(trace_export.span(tid, task, root, "experiment-item-task", str(start), str(end), same))
        traces.append(tid)
        for name in SCORES:
            if row[name] is not None:
                scores.append({"id": hex_id(f"eval-score:{run}:{case['id']}:{name}", 32), "traceId": tid,
                               "observationId": task, "name": name, "value": row[name], "dataType": "NUMERIC",
                               "timestamp": stamp})
    return spans, scores, traces


def ensure_dataset(base, auth, cases):
    """The dataset ID; each case becomes (or updates) one item, ARCHIVED when it is retired."""
    found = trace_export.post(base, "/api/public/datasets?limit=100", None, auth, method="GET").get("data") or []
    dataset = next((d for d in found if d.get("name") == DATASET), None) or trace_export.post(
        base, "/api/public/datasets", {"name": DATASET, "description": "Search test cases of the memory search: "
                                       "eval/recall-cases.toml of the notes repo"}, auth)
    for case in cases:
        trace_export.post(base, "/api/public/dataset-items", {
            "datasetName": DATASET, "id": case["id"], "input": {"request": case["request"]},
            "expectedOutput": {"must": case["must"], "good": case.get("good", [])},
            "metadata": {"project": case.get("project"), "added": str(case.get("added"))},
            "status": "ARCHIVED" if case.get("retired") else "ACTIVE"}, auth)
    return dataset["id"]


def ensure_configs(base, auth):
    """{score name: config ID}: one NUMERIC score config for each score of the tests."""
    found = trace_export.post(base, "/api/public/score-configs?limit=100", None, auth, method="GET").get("data") or []
    have = {c.get("name"): c.get("id") for c in found if c.get("dataType") == "NUMERIC" and not c.get("isArchived")}
    for name, (low, high, text) in SCORES.items():
        if name not in have:
            body = {"name": name, "dataType": "NUMERIC", "minValue": low, "description": text}
            body.update({"maxValue": high} if high is not None else {})
            have[name] = trace_export.post(base, "/api/public/score-configs", body, auth).get("id")
    return have


def send(env, run, active, all_cases, rows, meta, now):
    base, auth = trace_export.connect(env)
    project = (trace_export.post(base, "/api/public/projects", None, auth, method="GET").get("data") or [{}])[0]
    dataset_id = ensure_dataset(base, auth, all_cases)
    configs = ensure_configs(base, auth)
    exp_id = experiment_id(project.get("id"), dataset_id, run)
    spans, scores, traces = build(run, exp_id, dataset_id, active, rows, meta, now)
    for score in scores:
        if configs.get(score["name"]):
            score["configId"] = configs[score["name"]]
    trace_export.post(base, trace_export.OTEL_PATH, {"resourceSpans": [{
        "resource": {"attributes": [trace_export.attr("service.name", trace_export.SERVICE)]},
        "scopeSpans": [{"scope": SCOPE, "spans": spans}]}]}, auth)
    rejected, size = 0, trace_export.SCORES_PER_POST
    for first in range(0, len(scores), size):
        answer = trace_export.post(base, trace_export.SCORES_PATH, scores[first:first + size], auth)
        rejected += int(answer.get("rejected") or 0)
    runs = load_runs()
    runs[run] = {"time": now.isoformat(), "traces": traces}
    save_runs(runs)
    return (f"Langfuse: dataset {DATASET}, experiment run \"{run}\": {len(traces)} traces, {len(scores)} scores"
            + (f", {rejected} rejected." if rejected else "."))


def run(exec_cmd, note="", dry_run=False, env=None, now=None):
    """The test run. Returns the report."""
    env = {} if env is None else env
    now = now or datetime.now(timezone.utc)
    local = now.astimezone()
    active, all_cases = load_cases(today=local.date())
    answer = search(exec_cmd, active)
    rows = measure(active, answer)
    total = summary(rows)
    knowledge = knowledge_version()
    stamp = local.strftime("%Y-%m-%d %H:%M")
    name = f"{stamp} knowledge@{knowledge}"
    text = report(name, total, rows, answer)
    if dry_run:
        return text + "\nDry run: no row in eval/results.md, nothing sent."
    record(stamp, knowledge, answer, total, note)
    text += "\nOne row added to eval/results.md."
    if not env.get(trace_export.PUBLIC) or not env.get(trace_export.SECRET):
        return text + f"\nLangfuse: not sent (no keys). To send, run it under {trace_export.under('eval')}"
    meta = {"knowledge": knowledge, "basic_memory": answer.get("basic_memory"), "note": note or ""}
    return text + "\n" + send(env, name, active, all_cases, rows, meta, now)
