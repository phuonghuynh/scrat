"""Clean-up of the self-hosted Langfuse of the context trace (the memory quality loop).

- clean: the traces of the sessions in the export state whose last log row is older than the window
  (trace_export.WINDOW_DAYS). Each trace ID is a hash of the device and the session, so no list call is needed:
  Langfuse v4 in events_only mode has no route that lists or reads traces. Plan by default; with --apply it deletes
  them in batches of 100 (DELETE /api/public/traces; Langfuse deletes in the background) and drops the sessions
  from the state. A session that the state no longer lists is not deleted: `trace rebuild` clears the whole view.
  It also keeps the last 26 runs of the search tests: it deletes the traces of older runs, by the trace IDs
  that `scrat eval` keeps in its state file (Langfuse v4 has no route that lists or deletes a run).
- prune: the local images of the stack's own repos (Langfuse, ClickHouse, MinIO) whose tag trace/compose.yaml no
  longer names. PostgreSQL and Redis images can serve other stacks: never pruned. Plan by default.
- rebuild: the plan and the owner's typed confirmation; `scrat trace rebuild` runs the steps.
- LIFECYCLE: the MinIO rule for raw ingestion events, 30 days. `trace up` imports it each time; an import
  replaces the whole rule set, so a second import changes nothing.
"""
from datetime import datetime, timedelta, timezone
import os

from . import recall_eval
from . import trace_export

DELETE_PATH = "/api/public/traces"
BATCH = 100
RUNS_KEPT = 26
SHOWN = 10
EVENTS_DAYS = 30
PROJECT = "agent-trace"
OWN_REPOS = ("langfuse/langfuse", "langfuse/langfuse-worker", "clickhouse/clickhouse-server", "chainguard/minio")
LIFECYCLE = {"Rules": [{"ID": f"raw-events-{EVENTS_DAYS}-days", "Status": "Enabled", "Filter": {"Prefix": "events/"},
                        "Expiration": {"Days": EVENTS_DAYS}}]}
# Runs in the MinIO container: the root login comes from its own environment, never from a command line.
MINIO_IMPORT = ('MC_HOST_local="http://$MINIO_ROOT_USER:$MINIO_ROOT_PASSWORD@127.0.0.1:9000" '
                "mc ilm rule import local/langfuse")
REBUILD_PLAN = ("trace rebuild deletes all Langfuse data of the project agent-trace (docker compose down --volumes),\n"
                "starts the stack again (trace up), and exports the sessions of the last "
                f"{trace_export.WINDOW_DAYS} days from git.\n"
                "Lost: the experiment details in Langfuse. Kept: everything in git (logs/recall, logs/quality, eval).")


def old_sessions(state, now, days=trace_export.WINDOW_DAYS):
    """[(DEVICE:SESSION, last row time)] of the state entries older than the window, oldest first."""
    cutoff = now - timedelta(days=days)
    out = []
    for key, last in state.items():
        try:
            if datetime.fromisoformat(last) < cutoff:
                out.append((key, last))
        except (TypeError, ValueError):
            continue
    return sorted(out, key=lambda item: item[1])


def trace_id_of(key):
    device, _, session = key.rpartition(":")
    return trace_export.trace_id(device, session)


def old_runs(runs, kept=RUNS_KEPT):
    """The names of the eval runs before the last `kept` runs, oldest first."""
    ordered = sorted(runs, key=lambda name: str(runs[name].get("time", "")))
    return ordered[:-kept] if len(ordered) > kept else []


def delete(base, auth, ids):
    for start in range(0, len(ids), BATCH):
        trace_export.post(base, DELETE_PATH, {"traceIds": ids[start:start + BATCH]}, auth, method="DELETE")


def clean(apply=False, env=None, now=None):
    """Plan, or with apply delete, the traces of old sessions and old eval runs. Returns a short report."""
    env = os.environ if env is None else env
    now = now or datetime.now(timezone.utc)
    state, runs = trace_export.load_state(), recall_eval.load_runs()
    old, gone = old_sessions(state, now), old_runs(runs)
    cutoff = (now - timedelta(days=trace_export.WINDOW_DAYS)).date().isoformat()
    lines = [f"{len(old)} of {len(state)} exported sessions have their last row before {cutoff} "
             f"(the window: {trace_export.WINDOW_DAYS} days)."]
    lines += [f"- {key} (last row {last[:10]})" for key, last in old[:SHOWN]]
    lines += [f"- and {len(old) - SHOWN} more"] if len(old) > SHOWN else []
    lines.append(f"{len(gone)} of {len(runs)} search test runs are older than the last {RUNS_KEPT}.")
    lines += [f"- {name} ({len(runs[name].get('traces') or [])} traces)" for name in gone[:SHOWN]]
    if not old and not gone:
        return "\n".join(lines + ["Nothing to delete."])
    if not apply:
        return "\n".join(lines + ["Plan only: run again with --apply to delete these traces."])
    base, auth = trace_export.connect(env)
    keys = [key for key, _ in old]
    for start in range(0, len(keys), BATCH):
        batch = keys[start:start + BATCH]
        delete(base, auth, [trace_id_of(k) for k in batch])
        for key in batch:
            state.pop(key, None)
        trace_export.save_state(state)
    count = len(keys)
    for name in gone:
        ids = list(runs[name].get("traces") or [])
        delete(base, auth, ids)
        count += len(ids)
        runs.pop(name)
        recall_eval.save_runs(runs)
    return "\n".join(lines + [f"Deleted {count} traces (Langfuse removes them in the background). The export "
                              f"state keeps {len(state)} sessions, and {len(runs)} search test runs stay."])


def normal(ref):
    """'REPO:TAG' without the docker.io prefixes, with the tag 'latest' when the ref has none."""
    for prefix in ("docker.io/library/", "docker.io/"):
        if ref.startswith(prefix):
            ref = ref[len(prefix):]
    return ref if ":" in ref.rsplit("/", 1)[-1] else ref + ":latest"


def own_repo(repo):
    return any(repo == own or repo.endswith("/" + own) for own in OWN_REPOS)


def prune_candidates(images, current):
    """[REPO:TAG] of local images of the stack's own repos that `current` (the compose images) does not name.
    images: lines 'REPOSITORY:TAG' of `docker images`."""
    keep = {normal(ref) for ref in current}
    out = []
    for line in images:
        ref = line.strip()
        if not ref or "<none>" in ref:
            continue
        if own_repo(normal(ref).rpartition(":")[0]) and normal(ref) not in keep and ref not in out:
            out.append(ref)
    return sorted(out)


def prune_plan(refs, apply=False):
    if not refs:
        return "No old images of the stack: nothing to remove."
    lines = [f"{len(refs)} old images of the stack (trace/compose.yaml names other tags):"] + [f"- {r}" for r in refs]
    return "\n".join(lines + ["Removing them." if apply else "Plan only: run again with --apply to remove them."])


def confirm(ask, tty):
    """SystemExit unless the owner types the project name in a terminal (rebuild asks the owner first)."""
    if not tty:
        raise SystemExit("trace rebuild --apply asks the owner: run it in a terminal. Nothing changed.")
    if ask(f"Type {PROJECT} to delete all Langfuse data and rebuild it from git: ").strip() != PROJECT:
        raise SystemExit("Not confirmed: nothing changed.")
