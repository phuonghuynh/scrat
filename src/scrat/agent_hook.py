"""`scrat hook EVENT`: the Claude Code hooks of scrat. Standard library only.

Hooks: start (SessionStart), precompact, postcompact, guard (PreToolUse: credentials, see secret_guard.py, and SSH to
the guarded hosts, see ssh_guard.py), record (PostToolUse: the finish check marks, and day grants of credentials, see
creds_grants.py; in the background for Read, bm_read and bm_search: the read and search events of the recall log,
see reads.py; and the fix of a failed command), failure (PostToolUseFailure: the failed shell commands, see failures.py;
the guard refuses what an approved rule denies) and finish (Stop). From the 14th of each month, the daily ask of start also counts the designs that the
owner must decide (monthly.py). Start also gives one line with the notes of the repo that the last freshness check found
(freshness.py), and one line with the decision records of its docs (records.py).
Four tools run with Bash: `ack --reason "<why>"` (no task change is needed), `verdict "PATH=ok" ...` (the context
trace: the PostToolUse hook of the command logs the verdicts), `fix "PATH=fixed|accepted|edited|rejected|trimmed|kept"` (the fix
of a flagged note and the owner's decision: the hook logs them to logs/quality/) and `clean [--days 7]`.

Each hook reads the hook JSON on stdin. It reads files and runs local git only (no Docker, no network), and
it never fails a session: on an error it prints nothing and exits 0. For a worklog org, start only starts
`scrat tasks pull` in the background; it never waits for it. The finish check is in finish.py.
SCRAT_TODAY (YYYY-MM-DD) sets the day for tests.
"""
from datetime import date, datetime
import hashlib
import json
import os
import sys
import time
from types import SimpleNamespace

from . import agent_files
from . import calendar_md as cal
from . import claims
from . import creds_grants
from . import daily
from . import device_sync
from . import docs_home
from . import failures
from . import finish
from . import freshness
from . import hook_setup
from . import reads
from . import recall_report
from . import records
from . import repo_map
from . import reviews
from . import secret_guard
from . import ssh_guard
from . import todos
from . import worklog

MEMORY_LIMIT = 2000      # characters of memory context
TASK_LIMIT = 1000        # characters of task context
PRECOMPACT_LIMIT = 1500
RULES_LIMIT = 4000       # characters of the private rules file of the repo
TASKS_CLI = finish.TASKS_CLI
HOOKS = ("start", "precompact", "postcompact", "guard", "record", "failure", "finish", "end")
TOOLS = ("ack", "verdict", "fix", "clean")


def clip(text, limit):
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def first_sentence(text, limit=200):
    head = text.split(". ")[0]
    return clip(head if head.endswith(".") else head + ".", limit)


def hub_paths(project, shared):
    """The org hub note first, then the notes that the repo index note links."""
    paths = []
    org_hub = shared.get("orgs", {}).get(project.org or "", {}).get("hub")
    if org_hub:
        paths.append(org_hub)
    index = repo_map.index_note(project)
    for path in repo_map.linked_notes(index) if index else []:
        if path not in paths:
            paths.append(path)
    return paths


def memory_part(project, shared, source):
    index = repo_map.index_note(project)
    org = project.org or "no rule; ask the owner once, then add the folder to scrat.local.toml or the remote to scrat.toml"
    lines = [f"Project: {project.key} (org: {org})."]
    if index:
        lines.append(f"Read first: bm_read in project main: repos/{project.key}/index.md, then the notes and docs it links.")
    else:
        lines.append(f"No repo index note for {project.key} yet. Use the local docs.")
    hubs = [(p, repo_map.note_summary(p)) for p in hub_paths(project, shared)]
    hubs = [(p, s) for p, s in hubs if s]
    if hubs:
        lines.append("Design hub notes (read the full note before a design change; the docs win):")
        budget = MEMORY_LIMIT - len("\n".join(lines)) - 40
        each = max(200, budget // len(hubs)) if source == "compact" else 200
        for path, summary in hubs:
            text = clip(summary, each) if source == "compact" else first_sentence(summary)
            lines.append(f"- {path}: {text}")
    if source == "compact":
        lines.append("After this compaction: if the summary lists design changes that no hub note has, "
                     "update the docs, then the hub note, first.")
    return clip("\n".join(lines), MEMORY_LIMIT), [p for p, _ in hubs]


def rules_part(project):
    """The private rules of the repo (repo_map.private_rules), or ""."""
    file = repo_map.private_rules(project.key)
    if file is None:
        return ""
    try:
        text = file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return f"\n\nThe rules file of this repo cannot be read: {file}"
    more = f"\nThe file is longer. Read all of it: {file}" if len(text) > RULES_LIMIT else ""
    return f"\n\nThe owner's rules for this repo (private: do not copy them into the repo):\n{clip(text, RULES_LIMIT)}{more}" \
        if text else ""


def calendar_folder(project):
    """The calendar folder as the hook text gives it: relative to the notes repo, with / on each OS."""
    root = repo_map.ROOT
    folder = project.calendar.relative_to(root) if project.calendar.is_relative_to(root) else project.calendar
    return folder.as_posix()


def task_part(project, today, cfg):
    if not project.calendar:
        return "", 0
    settings = worklog.settings(cfg)
    on_github = bool(settings and project.org in settings.orgs)
    if on_github:
        worklog.start_background_pull(repo_map.ROOT)
    tasks, problems = cal.load(project.calendar)
    (overdue, due, no_date), (other_overdue, other_today) = cal.open_view(tasks, project.name, today)
    lines = [f"Tasks of {project.name} in the calendar {calendar_folder(project)} (today {today.isoformat()}):"]
    shown = 0
    for label, group in (("overdue", overdue), ("today", due), ("no date", no_date)):
        for task in group:
            when = f"{task.day.isoformat()} " if task.day and label == "overdue" else ""
            line = f"- {label} {when}{task.line()[6:]}"
            if len("\n".join(lines)) + len(line) > TASK_LIMIT - 250:
                lines.append(f"- … and more: run {TASKS_CLI} list")
                break
            lines.append(line)
            shown += 1
    if not shown:
        lines.append("- No open task for this repo.")
    lines.append(f"Other repos of {project.org}: {other_today} open today, {other_overdue} overdue.")
    if problems:
        lines.append(f"The calendar has {len(problems)} format problems: run {TASKS_CLI} check.")
    note = worklog.copy_note(cli=TASKS_CLI) if on_github else None
    if note:
        lines.append(note)
    where = f"the GitHub worklog ({settings.repo}); the Markdown is a read copy" if on_github else "the calendar"
    lines.append(f"When the work finishes something, log it; when it adds, ends or moves a task, update {where}: "
                 f"{TASKS_CLI} log|add|done|move|list (see --help). The finish check asks for it before a reply ends.")
    return clip("\n".join(lines), TASK_LIMIT), len(overdue) + len(due) + len(no_date)


def log_event(data, project, event, quality=False, **fields):
    """One row of the recall log (logs/recall/DEVICE/YYYY-MM.jsonl), or with quality=True of the quality log
    (logs/quality/DEVICE/YYYY.jsonl)."""
    _, local = repo_map.load_maps()
    now = datetime.now().astimezone()
    base = recall_report.quality_dir() if quality else recall_report.log_dir()
    folder = base / repo_map.device_name(local)
    folder.mkdir(parents=True, exist_ok=True)
    session = hashlib.sha256(str(data.get("session_id", "")).encode()).hexdigest()[:12]
    row = {"time": now.isoformat(timespec="seconds"), "device": repo_map.device_name(local), "session": session,
           "project": project.key if project else None, "event": event, **fields}
    with open(folder / (f"{now:%Y}.jsonl" if quality else f"{now:%Y-%m}.jsonl"), "a", encoding="utf-8") as out:
        out.write(json.dumps(row, ensure_ascii=False) + "\n")


def setup_part(local, cfg):
    """The lines about this device: agent files, the last sync, the hooks and the kit version. Starts the daily sync
    when it is due."""
    home, text = repo_map.ROOT, ""
    off = agent_files.drift() if (home / "agents").is_dir() else []
    if off:
        names = ", ".join(f"{kind} {name} ({state})" for kind, name, state in off[:5])
        text += (f"\n\nAgent files not in step with the notes repo: {names}. Run {finish.cli('install')} "
                 "(a preview), then add --apply.")
    kit = device_sync.kit_drift(cfg)
    by_hand = bool(kit) and device_sync.WINDOWS                     # the sync cannot replace the running kit
    setup = hook_setup.drift(home, repo_map.LOCAL_MAP) + ([kit] if kit else [])
    synced, syncing = device_sync.note(local), device_sync.start_background(home, local)
    text += f"\n\n{synced}" if synced else ""
    auto = [s for s in setup if not (by_hand and s == kit)]
    if auto and device_sync.enabled(local):
        text += (f"\n\nThis device is not in step with the notes repo ({', '.join(auto)}). The daily sync sets it up "
                 f"in the background{'' if syncing else ' at the first session of the next day'}; to do it now, run "
                 f"{finish.cli('sync')}. The new hooks load in the next session.")
    elif auto:
        text += (f"\n\nThis device is not in step with the notes repo ({', '.join(auto)}). Tell the owner, and with "
                 f"approval run {finish.cli('install')} (a preview), then add --apply.")
    if by_hand:
        text += (f"\n\nThis device runs {kit}. On Windows the sync cannot replace the running kit: tell the owner, and "
                 f"with approval run {device_sync.kit_command(cfg)}. The new version loads in the next session.")
    return text, setup, syncing


def start(data, today):
    began = time.perf_counter()
    source = data.get("source") or "startup"
    shared, local = repo_map.load_maps()
    project = repo_map.find_project(data.get("cwd") or os.getcwd(), shared, local)
    if project is None:
        print("scrat: this folder is not in a git repo, so no project memory or tasks were loaded.")
        return
    finish.begin(data, project)
    reads.begin(data, project.key)
    memory, hubs = memory_part(project, shared, source)
    own_docs = records.docs_checkouts(project, shared)
    extra = [line for line in (claims.start_line(data.get("session_id"), project, shared), freshness.start_line(project.key, hubs), records.start_line(project, shared),
                               docs_home.start_line(shared, project, finish.cli("docs get")),
                               reviews.start_line(project, shared, own_docs, TASKS_CLI),
                               reviews.other_line(project, shared, own_docs),
                               *(todos.start_lines(project, TASKS_CLI) if project.org != "skip" else [])) if line]
    memory += "".join("\n" + line for line in extra)
    tasks, open_count = task_part(project, today, shared) if project.org != "skip" else ("", 0)
    text = "Agent memory (scrat hooks):\n" + memory + rules_part(project) + ("\n\n" + tasks if tasks else "")
    try:                        # the daily ask of the org; files only
        ask = daily.start_lines(project, shared, today, source, TASKS_CLI) if project.org != "skip" else []
    except Exception as error:  # a bad state or board file never stops the start context
        ask = [f"Daily review: the check failed ({type(error).__name__}); {TASKS_CLI} daily still works."]
    text += ("\n\n" + "\n".join(ask)) if ask else ""
    device, setup, syncing = setup_part(local, shared)
    text += device
    print(text)
    log_event(data, project, "start", source=source, notes=hubs,
              versions={p: reads.version(repo_map.KNOWLEDGE / p) for p in hubs}, open_tasks=open_count,
              daily_ask=bool(ask), setup=setup, sync=syncing, chars=len(text),
              ms=round((time.perf_counter() - began) * 1000))


def precompact(data, today):
    shared, local = repo_map.load_maps()
    project = repo_map.find_project(data.get("cwd") or os.getcwd(), shared, local)
    if project is None:
        return
    paths = [f"repos/{project.key}/index.md"] + hub_paths(project, shared)
    lines = ["Instructions for the summary (scrat hook):",
             "- Keep the design decisions made in this session, each with the doc or note it belongs to.",
             "- Keep these note paths word for word: " + ", ".join(paths) + "."]
    if project.calendar and project.org != "skip":
        lines.append(f"- Keep the task IDs (t-xxxx) that this session added, closed or moved, and the calendar "
                     f"folder {calendar_folder(project)}.")
    lines.append("- End with a list 'Design changes not yet in a hub note', or write 'none'.")
    print(clip("\n".join(lines), PRECOMPACT_LIMIT))


def postcompact(data, today):
    shared, local = repo_map.load_maps()
    project = repo_map.find_project(data.get("cwd") or os.getcwd(), shared, local)
    if project is None:
        return
    summary = data.get("compact_summary") or ""
    paths = [f"repos/{project.key}/index.md"] + hub_paths(project, shared)
    log_event(data, project, "compact", trigger=data.get("trigger"), notes=paths,
              kept=[p for p in paths if p in summary], summary_chars=len(summary))


def guard(data, today):
    cfg, local = repo_map.load_maps()
    out = secret_guard.decide(data, cfg)
    if out is None:
        try:                    # the failure rules; a bad rules file never stops the guards
            out = failures.guard(data, local)
        except Exception as error:
            print(f"scrat hook guard (rules): {type(error).__name__}: {error}", file=sys.stderr)
    decision = (out or {}).get("hookSpecificOutput", {}).get("permissionDecision")
    if decision != "deny":
        notice = (out or {}).get("systemMessage")      # a day grant of a credential: a notice, no decision
        out = ssh_guard.decide(data, cfg, out if decision else None)
        if notice:
            out = {**(out or {}), "systemMessage": notice}
    if out:
        print(json.dumps(out))


def record(data, today):
    if data.get("tool_name") in reads.TOOLS:      # the context trace (async hook): log only, print nothing
        began = time.perf_counter()
        key, events = reads.record(data, repo_map.load_maps()[0])
        ms = round((time.perf_counter() - began) * 1000)
        for event, fields in events:
            log_event(data, SimpleNamespace(key=key) if key else None, event, **fields, ms=ms)
        return
    try:                        # an approved `scrat creds run --today` becomes a day grant (creds_grants.py)
        creds_grants.confirm(data)
    except Exception as error:
        print(f"scrat hook record (day grant): {type(error).__name__}: {error}", file=sys.stderr)
    cfg, local = repo_map.load_maps()
    hint = None
    try:                        # the fix of a failed command (failures.py)
        hint = failures.success(data, cfg, local)
    except Exception as error:
        print(f"scrat hook record (failure rules): {type(error).__name__}: {error}", file=sys.stderr)
    if data.get("tool_name") == "Bash":
        try:                    # the verdicts of `scrat hook verdict`
            key, events = reads.record_verdicts(data, cfg)
            for event, fields in events:
                log_event(data, SimpleNamespace(key=key) if key else None, event, **fields)
        except Exception as error:
            print(f"scrat hook record (verdict): {type(error).__name__}: {error}", file=sys.stderr)
        try:                    # the fix steps of `scrat hook fix`
            key, events = reads.record_fixes(data, cfg)
            for event, fields in events:
                log_event(data, SimpleNamespace(key=key) if key else None, event, quality=True, **fields)
        except Exception as error:
            print(f"scrat hook record (fix): {type(error).__name__}: {error}", file=sys.stderr)
    out = finish.record(data, cfg) or hint
    try:                        # the claim of the checkout; a warning when another session edits it too
        path = finish.edited_path(data)
        warning = claims.edit(data.get("session_id"), path, cfg) if path else None
        out = out or (finish.post_context(warning) if warning else None)
    except Exception as error:
        print(f"scrat hook record (claims): {type(error).__name__}: {error}", file=sys.stderr)
    if out:
        print(json.dumps(out))


def failure(data, today):
    out = failures.failure(data, *repo_map.load_maps())
    if out:
        print(json.dumps(out))


def end(data, today):
    claims.end(data.get("session_id"))


def stop(data, today):
    out = finish.finish(data, repo_map.load_maps()[0], reads.unjudged)
    if out:
        print(json.dumps(out))


def tools(command, args):
    """ack, verdict, fix and clean: run by the agent or the owner with Bash, never by Claude Code as a hook.
    Returns the exit code."""
    if command == "fix":
        try:
            items = reads.parse_fixes(args)
        except ValueError as error:
            print(f"{error}.\nUsage: {reads.FIX_USAGE}")
            return 2
        print(f"Recorded {len(items)} fix step{'' if len(items) == 1 else 's'} "
              f"({', '.join(step for _, step in items)}). The PostToolUse hook of this Bash command writes them to "
              "logs/quality/; run it with the agent's Bash tool.")
    elif command == "verdict":
        try:
            by, items = reads.parse_verdicts(args)
        except ValueError as error:
            print(f"{error}.\nUsage: {reads.VERDICT_USAGE}")
            return 2
        counts = ", ".join(f"{sum(1 for i in items if i[1] == v)} {v}" for v in (*reads.VERDICTS, "missing")
                           if any(i[1] == v for i in items))
        print(f"Recorded {len(items)} verdict{'' if len(items) == 1 else 's'} by {by} ({counts}). The PostToolUse "
              "hook of this Bash command writes them to the recall log; run it with the agent's Bash tool.")
    elif command == "ack":
        reason = args[args.index("--reason") + 1].strip() if "--reason" in args[:-1] else ""
        if not reason:
            print('Give the reason in one line: scrat hook ack --reason "<why no task change is needed>"')
            return 2
        print("Recorded. The finish check clears the marks of this session (the PostToolUse hook reads this command).")
    else:
        try:
            days = int(args[args.index("--days") + 1]) if "--days" in args[:-1] else finish.KEEP_DAYS
        except ValueError:
            print("Usage: scrat hook clean [--days N]")
            return 2
        print(f"Deleted {finish.clean(days)} session state files older than {days} days.")
    return 0


USAGE = ("Usage: scrat hook EVENT (Claude Code runs it, with the hook JSON on stdin): " + ", ".join(HOOKS)
         + "\n       scrat hook ack --reason \"<why>\" | verdict \"PATH=ok\" ... | fix \"PATH=fixed\" ... | "
         "clean [--days N]")


def main(argv):
    """Returns the exit code. A hook always returns 0."""
    command, args = (argv[0], list(argv[1:])) if argv else ("", [])
    if command in TOOLS:
        return tools(command, args)
    if command not in HOOKS:
        print(USAGE)
        return 0 if command in ("-h", "--help") else 2
    try:
        raw = sys.stdin.read() if not sys.stdin.isatty() else ""
        data = json.loads(raw) if raw.strip() else {}
        today = date.fromisoformat(os.environ["SCRAT_TODAY"]) if os.environ.get("SCRAT_TODAY") else date.today()
        {"start": start, "precompact": precompact, "postcompact": postcompact, "guard": guard,
         "record": record, "failure": failure, "finish": stop, "end": end}[command](data, today)
    except Exception as error:  # a hook must never break the session
        print(f"scrat hook {command}: {type(error).__name__}: {error}", file=sys.stderr)
    return 0
