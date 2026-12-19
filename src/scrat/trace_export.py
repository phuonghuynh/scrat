"""Export the recall log to the self-hosted Langfuse of the context trace.

By hand only, with the Langfuse keys of the credential that `credential` of the [trace] table names:
  scrat creds run NAME -- scrat trace export [--since D] [--all]
`--dry-run` needs no credential: it counts what an export would send, and sends nothing.

Mapping of the rows of logs/recall/DEVICE/YYYY-MM.jsonl (OpenTelemetry JSON to /api/public/otel/v1/traces):
- One trace for each session (device + session hash). Name: the project key. session.id: the session hash.
  user.id: the device. Tags: the device and the repo name. A root span "session" from the first to the last row.
- One child observation for each row: start and compact (span); read, search and verdict (event). The name of a
  read is "read REPO:PATH" (a memory note: "read PATH"), so the UI can count reads by path.
- Scores (/api/public/scores) for each verdict on a path, on the read observation of that path in the session
  (else on the verdict event): verdict (CATEGORICAL: ok, stale, wrong, unused), correct (NUMERIC: ok 1, stale and
  wrong 0) and needed (NUMERIC: unused 0, else 1). A `missing` verdict gives verdict = missing on the trace, with
  the topic as the comment.
- The quality log (logs/quality/DEVICE/YYYY.jsonl) joins the sessions: a `fix` row is one event, and an owner's
  decision on a fix (accepted, edited, rejected) is the score suggestion (CATEGORICAL), on the read of that path.
- Scores computed from the log, with no agent opinion: read_through (on the trace: the part of the start notes
  given in the session that the session read) and search_hit_read (on each search: 1 when the session read one of
  its top hits later, else 0).
- The window: a session whose last row is older than WINDOW_DAYS is not sent;
  `scrat trace clean` deletes its trace (trace_admin.py).
- IDs are hashes of the device, the session and the log line, so a second export writes the same IDs. Langfuse
  stores them in ClickHouse ReplacingMergeTree tables (version: the ingestion time): a background merge keeps the
  newest copy; before the merge, a read can show both. So an export holds back a session whose last row is less
  than SETTLE_MINUTES old (it is likely still running), and sends each session once when it can. The state file
  lists the sessions sent with their last row time; a session is sent again only when it has new rows (--all:
  every settled session).
- Only log fields go out: paths, versions, counts, verdict reasons (no prompt, file or summary text). The URL
  must be this machine or a private LAN address (never a cloud service). The keys never go to the output.
"""
import base64
from collections import defaultdict
from itertools import chain
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from . import freshness
from . import recall_report
from . import repo_map

DEFAULT_URL = "http://127.0.0.1:3100"
OTEL_PATH = "/api/public/otel/v1/traces"
SCORES_PATH = "/api/public/scores"
HEALTH_PATH = "/api/public/health"
SESSIONS_PER_POST = 50
SETTLE_MINUTES = 30                                     # a session with a newer row is likely still running
WINDOW_DAYS = 180                                       # Langfuse keeps the sessions of the last 180 days
SCORES_PER_POST = 100
NO_SESSION = hashlib.sha256(b"").hexdigest()[:12]      # a hook call with no session ID
SPANS = ("start", "compact")
CORRECT = {"ok": 1, "stale": 0, "wrong": 0}
FIX_DECISIONS = ("accepted", "edited", "rejected")         # the owner's decision on a fix: the score suggestion
LEVELS = {"stale": "WARNING", "wrong": "ERROR", "missing": "WARNING"}
PUBLIC, SECRET, URL = "LANGFUSE_LOCAL_PUBLIC_KEY", "LANGFUSE_LOCAL_SECRET_KEY", "LANGFUSE_LOCAL_URL"
SCOPE = {"name": "scrat.recall-log", "version": "1"}
SERVICE = "scrat"


def credential(cfg=None):
    """The scrat creds name of the Langfuse keys: `credential` of the [trace] table, else <name>."""
    cfg = repo_map.load_maps()[0] if cfg is None else cfg
    return str((cfg.get("trace") or {}).get("credential") or "<name>")


def under(sub, names=None):
    """The command that runs `scrat SUB` under credentials: names, else the Langfuse credential."""
    home = f'scrat --home "{repo_map.ROOT.as_posix()}"'
    return f"{home} creds run {names or credential()} -- {home} {sub}"


def hex_id(text, size):
    return hashlib.sha256(text.encode()).hexdigest()[:size]


def trace_id(device, session):
    """The Langfuse trace ID of a session: the same for each export, so clean can delete it with no list call."""
    return hex_id(f"trace:{device}:{session}", 32)


def nanos(stamp, extra=0):
    return str(int(datetime.fromisoformat(stamp).timestamp()) * 1_000_000_000 + extra)


def utc(stamp):
    return datetime.fromisoformat(stamp).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def attr(key, value):
    if isinstance(value, bool):
        typed = {"boolValue": value}
    elif isinstance(value, int):
        typed = {"intValue": str(value)}
    elif isinstance(value, (list, tuple)):
        typed = {"arrayValue": {"values": [{"stringValue": str(item)} for item in value]}}
    elif isinstance(value, dict):
        typed = {"stringValue": json.dumps(value, ensure_ascii=False, sort_keys=True)}
    else:
        typed = {"stringValue": str(value)}
    return {"key": key, "value": typed}


def read_rows(folder, since=None, prefix=""):
    """(position 'PREFIXDEVICE/FILE.jsonl:LINE', row) of each log row from the date `since` (YYYY-MM-DD) on.
    FILE is YYYY-MM (the recall log) or YYYY (the quality log)."""
    for file in sorted(folder.glob("*/*.jsonl")):
        if since and file.stem < since[:len(file.stem)]:
            continue
        for no, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("time") and not (since and str(row["time"])[:10] < since):
                yield f"{prefix}{file.parent.name}/{file.name}:{no}", row


def sessions(rows):
    out = defaultdict(list)
    for where, row in rows:
        if row.get("session") and row["session"] != NO_SESSION:
            out[(row.get("device") or "device", row["session"])].append((where, row))
    return out


def page(row):
    """'PATH' for a memory note, 'REPO:PATH' for a docs page."""
    repo, path = row.get("repo"), row.get("path")
    return path if repo == recall_report.MEMORY else f"{repo}:{path}"


def describe(row):
    """(name, input, output, metadata, level) of one log row."""
    event = row.get("event") or "event"
    skip = {"time", "device", "session", "project", "event"}
    meta = {k: v for k, v in row.items() if k not in skip}
    if event == "start":
        return "start", ", ".join(row.get("notes") or []) or "no hub notes", None, meta, None
    if event == "compact":
        return "compact", ", ".join(row.get("kept") or []), None, meta, None
    if event == "read" and row.get("path"):
        return f"read {page(row)}", page(row), None, meta, None
    if event == "search":
        return "search", f"a query of {row.get('query_chars')} characters", ", ".join(row.get("paths") or []), meta, None
    if event == "fix" and row.get("path"):
        return f"fix {page(row)} {row.get('step')}", page(row), row.get("step"), meta, None
    if event == "verdict":
        verdict = row.get("verdict")
        target = page(row) if row.get("path") else str(row.get("reason") or "")
        output = f"{verdict}: {row.get('reason')}" if row.get("reason") else verdict
        return f"verdict {verdict} {target}", target, output, meta, LEVELS.get(verdict)
    return event, event, None, meta, None


def session_text(project, device, items, summary):
    """(input, output) of a session, for the messages view: log fields only (no prompt or file text)."""
    notes = next((r.get("notes") for _, r in items if r.get("event") == "start"), None)
    given = f"Project {project} on {device}.\nStart context: " + (", ".join(notes) if notes else "no hub notes") + "."
    reads, last = [], {}
    for _, row in items:
        if row.get("event") == "read" and row.get("path") and page(row) not in reads:
            reads.append(page(row))
        elif row.get("event") == "verdict" and row.get("path"):
            reason = f" ({row['reason']})" if row.get("reason") else ""
            last[page(row)] = f"{row.get('verdict')}{reason}"
    judged_only = [p for p in last if p not in reads]                 # an owner correction of a note not read
    lines = [summary + "."]
    lines += [f"- {p}: {last.get(p, 'no verdict')}" for p in reads + judged_only]
    lines += [f"- missing: {r.get('reason')}" for _, r in items if r.get("event") == "verdict" and not r.get("path")]
    return given, "\n".join(lines)


def span(trace_id, span_id, parent, name, start, end, attributes):
    out = {"traceId": trace_id, "spanId": span_id, "name": name, "kind": 1, "startTimeUnixNano": start,
           "endTimeUnixNano": end, "attributes": attributes}
    if parent:
        out["parentSpanId"] = parent
    return out


def position(item):
    """Sort key of a row: its time, then its file and line, so the IDs do not depend on the input order."""
    where, row = item
    file, _, line = where.rpartition(":")
    return str(row["time"]), file, int(line) if line.isdigit() else 0


def build(device, session, items):
    """(spans, scores) of one session."""
    items = sorted(items, key=position)
    tid, root_id = trace_id(device, session), hex_id(f"root:{device}:{session}", 16)
    project = next((r["project"] for _, r in items if r.get("project")), None) or "no project"
    events = [r.get("event") for _, r in items]
    verdicts = defaultdict(int)
    for _, row in items:
        if row.get("event") == "verdict":
            verdicts[row.get("verdict")] += 1
    summary = (f"{events.count('read')} reads, {events.count('search')} searches, verdicts: "
               + (", ".join(f"{n} {v}" for v, n in sorted(verdicts.items())) or "none"))
    given, told = session_text(project, device, items, summary)
    # v4 shows the trace input and output from the root observation (the session and messages views).
    root = [attr("langfuse.trace.name", project), attr("session.id", session), attr("user.id", device),
            attr("langfuse.trace.tags", [device, project.rsplit("/", 1)[-1]]), attr("langfuse.trace.input", given),
            attr("langfuse.trace.output", told), attr("langfuse.observation.input", given),
            attr("langfuse.observation.output", told), attr("langfuse.trace.metadata.device", device),
            attr("langfuse.trace.metadata.project", project), attr("langfuse.observation.type", "span")]
    same = [attr("session.id", session), attr("user.id", device)]     # v4 filters observations by these
    spans = [span(tid, root_id, None, "session", nanos(items[0][1]["time"]),
                  nanos(items[-1][1]["time"], 1_000_000_000), root)]
    scores, read_ids = [], {}
    for index, (where, row) in enumerate(items, 1):
        span_id = hex_id(f"row:{device}:{where}", 16)
        name, given, output, meta, level = describe(row)
        attributes = [attr("langfuse.observation.type", "span" if row.get("event") in SPANS else "event"),
                      attr("langfuse.observation.input", given), *same]
        attributes += [attr("langfuse.observation.output", output)] if output else []
        attributes += [attr("langfuse.observation.level", level)] if level else []
        attributes += [attr(f"langfuse.observation.metadata.{k}", v) for k, v in meta.items() if v is not None]
        start = nanos(row["time"], index * 1000)               # keeps the order of rows of the same second
        end = nanos(row["time"], index * 1000 + (int(row.get("ms") or 0) * 1_000_000 if row.get("event") in SPANS else 0))
        spans.append(span(tid, span_id, root_id, name, start, end, attributes))
        if row.get("event") == "read" and row.get("path"):
            read_ids[(row.get("repo"), row["path"])] = span_id
        elif row.get("event") == "verdict":
            scores += verdict_scores(row, where, device, tid, read_ids.get((row.get("repo"), row.get("path")))
                                     or span_id)
        elif row.get("event") == "fix" and row.get("step") in FIX_DECISIONS:
            observation = read_ids.get((row.get("repo"), row.get("path"))) or span_id
            fix_meta = {k: row.get(k) for k in ("repo", "path", "way", "after")}
            scores.append({"id": hex_id(f"score:{device}:{where}:suggestion", 32), "name": "suggestion",
                           "dataType": "CATEGORICAL", "value": row["step"], "traceId": tid,
                           "observationId": observation, "timestamp": utc(row["time"]), "metadata": fix_meta})
        elif row.get("event") == "search":
            later = memory_reads(items[index:])
            scores.append(measure(f"score:{device}:{where}:search_hit_read", "search_hit_read", tid, row["time"],
                                  1 if set(row.get("paths") or []) & later else 0, span_id))
    given = {p for _, r in items if r.get("event") == "start" for p in r.get("notes") or []}
    if given:
        read = given & memory_reads(items)
        scores.append(measure(f"score:{device}:{session}:read_through", "read_through", tid, items[-1][1]["time"],
                              round(len(read) / len(given), 3), None,
                              {"given": len(given), "read": len(read), "unread": sorted(given - read)[:10]}))
    return spans, scores


def memory_reads(items):
    """The memory note paths that these rows read."""
    return {r["path"] for _, r in items if r.get("event") == "read" and r.get("repo") == recall_report.MEMORY
            and r.get("path")}


def measure(key, name, trace_id, time, value, observation=None, metadata=None):
    """A NUMERIC score that the export computes from the log, with no agent opinion."""
    score = {"id": hex_id(key, 32), "name": name, "dataType": "NUMERIC", "value": value, "traceId": trace_id,
             "timestamp": utc(time), "metadata": {"source": "computed from the recall log", **(metadata or {})}}
    if observation:
        score["observationId"] = observation
    return score


def verdict_scores(row, where, device, trace_id, observation):
    verdict, reason = row.get("verdict"), row.get("reason") or None
    base = {"traceId": trace_id, "timestamp": utc(row["time"]),
            "metadata": {k: row.get(k) for k in ("by", "repo", "path", "version")}}
    if not row.get("path"):
        values = [("verdict", "CATEGORICAL", verdict)]
    else:
        base["observationId"] = observation
        values = [("verdict", "CATEGORICAL", verdict), ("needed", "NUMERIC", 0 if verdict == "unused" else 1)]
        values += [("correct", "NUMERIC", CORRECT[verdict])] if verdict in CORRECT else []
    out = []
    for name, kind, value in values:
        score = {**base, "id": hex_id(f"score:{device}:{where}:{name}", 32), "name": name, "dataType": kind,
                 "value": value}
        if reason:
            score["comment"] = reason
        out.append(score)
    return out


def check_url(url):
    """The base URL, when its host is this machine or a private address. Else SystemExit."""
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    try:
        local = host == "localhost" or ipaddress.ip_address(host).is_loopback or ipaddress.ip_address(host).is_private
    except ValueError:
        local = False
    if parts.scheme not in ("http", "https") or not local:
        raise SystemExit(f"Refused: {url} is not this machine or a private LAN address: the trace never goes to a "
                         "cloud service.")
    return url.rstrip("/")


def post(base, path, body, auth=None, method="POST"):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json",
                                              **({"Authorization": f"Basic {auth}"} if auth else {})})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            text = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        raise SystemExit(f"Langfuse {path}: HTTP {error.code}: {error.read().decode('utf-8', 'replace')[:400]}")
    except (urllib.error.URLError, OSError) as error:
        raise SystemExit(f"Langfuse is not reachable at {base} ({error}). Start it: scrat trace up.")
    try:
        return json.loads(text) if text.strip() else {}
    except ValueError:
        return {}


def state_file():
    return freshness.state_file().parent / "langfuse-export.json"


def load_state():
    """{"DEVICE:SESSION": last row time} of the sessions that Langfuse holds."""
    try:
        state = json.loads(state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def save_state(state):
    state_file().parent.mkdir(parents=True, exist_ok=True)
    state_file().write_text(json.dumps(state, indent=1), encoding="utf-8")


def connect(env):
    """(base URL, basic auth) after a health check. Needs the Langfuse keys; never prints them."""
    if not env.get(PUBLIC) or not env.get(SECRET):
        raise SystemExit(f"No Langfuse keys: run it under {under('trace export')}")
    base = check_url(env.get(URL) or DEFAULT_URL)
    auth = base64.b64encode(f"{env[PUBLIC]}:{env[SECRET]}".encode()).decode()
    post(base, HEALTH_PATH, None, method="GET")
    return base, auth


def run(since=None, send_all=False, dry_run=False, env=None, now=None):
    """Export the settled sessions with new rows. Returns a short report (no key, no URL secret)."""
    env = os.environ if env is None else env
    now = now or datetime.now(timezone.utc)
    groups = sessions(chain(read_rows(recall_report.log_dir(), since),
                            read_rows(recall_report.quality_dir(), since, "quality/")))
    state = load_state()
    last = {f"{d}:{s}": max(str(r["time"]) for _, r in items) for (d, s), items in groups.items()}
    active = {k for k in groups
              if (now - datetime.fromisoformat(last[f"{k[0]}:{k[1]}"])).total_seconds() < SETTLE_MINUTES * 60}
    old = {k for k in groups if datetime.fromisoformat(last[f"{k[0]}:{k[1]}"]) < now - timedelta(days=WINDOW_DAYS)}
    todo = sorted(k for k in groups if k not in active and k not in old
                  and (send_all or state.get(f"{k[0]}:{k[1]}") != last[f"{k[0]}:{k[1]}"]))
    built = {key: build(*key, groups[key]) for key in todo}
    spans = sum(len(s) for s, _ in built.values())
    scores = sum(len(c) for _, c in built.values())
    head = (f"{len(todo)} of {len(groups)} sessions to send: {spans} observations, {scores} scores."
            + (f" {len(active)} still active (a row in the last {SETTLE_MINUTES} minutes): later." if active else "")
            + (f" {len(old)} older than the window ({WINDOW_DAYS} days): not sent." if old else ""))
    if dry_run or not todo:
        return head + (" Dry run: nothing sent." if dry_run else " Nothing new.")
    base, auth = connect(env)
    rejected = []
    for start in range(0, len(todo), SESSIONS_PER_POST):
        keys = todo[start:start + SESSIONS_PER_POST]
        body = {"resourceSpans": [{"resource": {"attributes": [attr("service.name", SERVICE)]},
                                   "scopeSpans": [{"scope": SCOPE, "spans": [s for k in keys for s in built[k][0]]}]}]}
        answer = post(base, OTEL_PATH, body, auth)
        partial = answer.get("partialSuccess") or {}
        if int(partial.get("rejectedSpans") or 0):
            rejected.append(f"{partial['rejectedSpans']} observations: {partial.get('errorMessage', '')[:200]}")
        batch = [score for k in keys for score in built[k][1]]
        for first in range(0, len(batch), SCORES_PER_POST):
            answer = post(base, SCORES_PATH, batch[first:first + SCORES_PER_POST], auth)
            if int(answer.get("rejected") or 0):
                errors = "; ".join(e.get("message", "")[:120] for e in answer.get("errors", [])[:3])
                rejected.append(f"{answer['rejected']} scores: {errors}")
        state.update({f"{d}:{s}": last[f"{d}:{s}"] for d, s in keys})
        save_state(state)
    return head + " Sent." + ("" if not rejected else " Rejected: " + " | ".join(rejected))
