"""The commands of the memory quality loop and the context trace: `scrat eval`, `scrat judge`, `scrat quality weekly`
and `scrat trace`. They need the extra `scrat[quality]` only for the judge channel claude-api.

- The Langfuse stack is trace/compose.yaml of the kit (Compose project `agent-trace`). Its keys (TRACE_KEYS) come
  from the credential that `credential` of the [trace] table names: `scrat creds run NAME -- scrat trace up`.
- The search tests run in the memory container of `scrat memory up`. The cases and the results are in eval/ of the
  notes repo: recall-cases.toml, results.md and judge-gate.toml.
- clean, prune and rebuild print their plan; --apply does it. rebuild asks the owner to type the project name.
"""
from datetime import date, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys

TRACE_FILE = Path(__file__).resolve().parent / "trace" / "compose.yaml"
TRACE = ["docker", "compose", "-f", str(TRACE_FILE)]
TRACE_KEYS = [f"LANGFUSE_LOCAL_{k}" for k in ("USER", "PASS", "PUBLIC_KEY", "SECRET_KEY", "POSTGRES_PASSWORD",
                                                "CLICKHOUSE_PASSWORD", "REDIS_AUTH", "MINIO_PASSWORD",
                                                "NEXTAUTH_SECRET", "SALT", "ENCRYPTION_KEY")]
KEYS_HELP = ("The Langfuse credential gives " + ", ".join(TRACE_KEYS) + ". LANGFUSE_LOCAL_PORT (default 3100) and "
             "LANGFUSE_LOCAL_URL are optional. Use hex values for the passwords.")


def run(home, *args, **kwargs):
    return subprocess.run(args, cwd=str(home), check=True, **kwargs)


def placeholders(env=None):
    """Compose needs a value for each key to read the file; down, ps and config --images use none of them."""
    env = os.environ if env is None else env
    return {**env, **{k: env.get(k) or "unused" for k in TRACE_KEYS}}


def trace(home, action, since=None, send_all=False, dry_run=False, apply=False):
    """`scrat trace ACTION`. Returns the exit code."""
    from . import trace_admin
    from . import trace_export
    if action == "export":
        print(trace_export.run(since and since.isoformat(), send_all, dry_run))
        return 0
    if action == "clean":
        print(trace_admin.clean(apply))
        return 0
    if action == "prune":
        print(prune(home, apply))
        return 0
    if action == "rebuild":
        print(trace_admin.REBUILD_PLAN)
        if not apply:
            print(f"Plan only: run again with --apply; it asks you to type {trace_admin.PROJECT}.")
            return 0
        trace_admin.confirm(input, sys.stdin.isatty())
    if action in ("up", "rebuild"):
        missing = [k for k in TRACE_KEYS if not os.environ.get(k)]
        if missing:
            raise SystemExit(f"{len(missing)} Langfuse keys are missing. Run: {trace_export.under('trace ' + action)}\n"
                             + KEYS_HELP)
        if action == "rebuild":
            run(home, *TRACE, "down", "--volumes")
        run(home, *TRACE, "up", "-d", "--wait", "--wait-timeout", "600")
        run(home, *TRACE, "exec", "-T", "minio", "sh", "-c", trace_admin.MINIO_IMPORT,
            input=json.dumps(trace_admin.LIFECYCLE).encode(), capture_output=True)
        print(f"MinIO: raw ingestion events expire after {trace_admin.EVENTS_DAYS} days.")
        print(f"Langfuse is up: http://localhost:{os.environ.get('LANGFUSE_LOCAL_PORT', '3100')} "
              "(sign in with the user and password of the Langfuse credential).")
        if action == "rebuild":
            trace_export.state_file().unlink(missing_ok=True)
            first = (date.today() - timedelta(days=trace_export.WINDOW_DAYS)).isoformat()
            print(trace_export.run(first, True))
        return 0
    run(home, *TRACE, *(["down"] if action == "down" else ["ps"]), env=placeholders())
    return 0


def prune(home, apply=False):
    """The plan, or with apply the removal, of the old image tags of the Langfuse stack. Returns the plan."""
    from . import trace_admin
    current = run(home, *TRACE, "config", "--images", env=placeholders(), capture_output=True, text=True).stdout.split()
    images = run(home, "docker", "images", "--format", "{{.Repository}}:{{.Tag}}", capture_output=True,
                 text=True).stdout.splitlines()
    refs = trace_admin.prune_candidates(images, current)
    for ref in refs if apply else []:
        run(home, "docker", "image", "rm", ref)
    return trace_admin.prune_plan(refs, apply)


def search_command(home, cfg):
    """The command that runs a Python script from stdin in the memory container."""
    from . import memory
    return memory.exec_memory(home, cfg, "python", "-")


def evaluate(home, cfg, note="", dry_run=False):
    from . import recall_eval
    return recall_eval.run(search_command(home, cfg), note, dry_run, os.environ)


def judge(cfg, action="sample", limit=20, dry_run=False, channel=None):
    from . import judge as judge_module
    if action == "candidates":
        return judge_module.candidates(cfg)
    if action == "gate":
        return judge_module.run_gate(cfg, os.environ, dry_run=dry_run, channel=channel)
    return judge_module.run_sample(cfg, os.environ, limit=limit, dry_run=dry_run, channel=channel)


def tasks_runner(home):
    """tasks(*args): `scrat tasks ARGS` for the notes repo, in a child process; its output."""
    def tasks(*args):
        return run(home, sys.executable, "-m", "scrat", "--home", str(home), "tasks", *args, capture_output=True,
                   text=True).stdout
    return tasks


def worklog_step(home, cfg, local, today, dry_run):
    from . import quality_weekly as qw
    from . import repo_map
    project = repo_map.find_project(home, cfg, local)
    if project is None or project.calendar is None:
        raise SystemExit("The notes repo has no task calendar: give its org a calendar in the [orgs] table.")
    return qw.worklog(tasks_runner(home), project.calendar, today, dry_run, project.name)


def weekly(home, dry_run=False):
    """`scrat quality weekly`. Returns the exit code: 1 when a step failed."""
    from . import judge as judge_module
    from . import notes_archive
    from . import notes_build
    from . import quality_weekly as qw
    from . import recall_eval
    from . import recall_report
    from . import repo_map
    from . import rules
    from . import trace_admin
    from . import trace_export
    cfg, local = repo_map.load_maps()
    steps = [
        ("pull", lambda: qw.pull(home, dry_run)),
        ("export", lambda: trace_export.run(None, False, dry_run)),
        ("eval", lambda: qw.eval_step(lambda: recall_eval.run(search_command(home, cfg), "weekly", dry_run,
                                                              os.environ), qw.last_recall())),
        ("report", lambda: qw.report_step(recall_report.run(cfg))),
        ("judge", lambda: qw.judge_step(judge_module.run_sample(cfg, os.environ, dry_run=dry_run))),
        ("clean", lambda: qw.clean_step(trace_admin.clean(False), prune(home, False))),
        ("notes", lambda: notes_build.weekly_step(cfg, home, dry_run)),
        ("retire", lambda: notes_archive.weekly_step(cfg, home)),
        ("rules", lambda: rules.weekly_step(date.today())),
        ("worklog", lambda: worklog_step(home, cfg, local, date.today(), dry_run)),
    ]
    text, failed = qw.run(steps, dry_run, local)
    print("\n" + text)
    return 1 if failed else 0
