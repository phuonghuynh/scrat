"""The read record of the context trace. Standard library only.

PostToolUse of Read, bm_read and bm_search, run in the background (`async`). It logs paths and versions only:
no file content, no query text.
- A memory note: repo "memory", path relative to knowledge/ (the form of the start event and of bm_read).
  The read copies of the tasks (knowledge/tasks/) are not notes.
- A docs page: repo = its key in the [docs] table, path relative to that checkout. Markdown files only.
- version: the git blob hash of the file as read, first 12 characters, computed with no git process. It is the
  git hash when the working file is the same as the file in the index.
- A `read` event comes once for each path and version in a session (the session state of finish.py).
  A `search` event comes for each bm_search: the top paths with their versions, the query as a hash and a length.
- A `verdict` event comes for each item of `scrat hook verdict`, run with Bash: the PostToolUse hook of the
  Bash command reads the items, as for `ack`. The verdict takes the version that the session read. The paths
  judged at that version leave the list of the finish check.
- A `fix` event comes for each item of `scrat hook fix`: `PATH=fixed` after an agent
  edits a flagged note, then the owner's decision `PATH=accepted`, `edited` or `rejected`. It goes to the quality log
  (logs/quality/DEVICE/YYYY.jsonl), never to the verdicts: a fix gives no `ok`. `before` is the version that the
  session read, `after` the version of the file now. No text.
Until the notes repo moves to scrat, the older form `agent_hook.py verdict|fix` counts too.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex

from . import finish
from . import repo_map

BM_READ = "mcp__basic-memory__bm_read"
BM_SEARCH = "mcp__basic-memory__bm_search"
TOOLS = {"Read", BM_READ, BM_SEARCH}
MEMORY = "memory"
BM_PROJECT = "main"                   # the Basic Memory project that indexes knowledge/
SKIP_NOTES = ("tasks/",)
SEARCH_TOP = 5
SEARCH_LINE = re.compile(r"^- (\S+?\.md) \| ", re.M)
VERDICTS = ("ok", "stale", "wrong", "unused")
NEEDS_REASON = ("stale", "wrong")
REASON_MAX = 200
VERDICT_CMD = re.compile(finish.command(r"agent_hook\.py", "hook") + r"\s+verdict\b([^\n]*)")
FIX_CMD = re.compile(finish.command(r"agent_hook\.py", "hook") + r"\s+fix\b([^\n]*)")
FIX_STEPS = ("fixed", "accepted", "edited", "rejected", "trimmed", "kept")    # fixed: the agent; the others: the owner
FIX_USAGE = 'scrat hook fix "PATH=fixed" | "PATH=accepted" | "PATH=edited" | "PATH=rejected" | "PATH=trimmed" | "PATH=kept"'
SHELL_STOP = {"&&", "||", ";", "|", "&", ";;"}
VERDICT_USAGE = ('scrat hook verdict [--by owner] "PATH=ok" "PATH=stale:<reason>" '
                 '"PATH=wrong:<reason>" "PATH=unused" "missing:<topic>"')


def version(file):
    try:
        data = Path(file).read_bytes()
    except OSError:
        return None
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()[:12]


def docs_roots(cfg):
    """(docs key, real path of its checkout), the deepest folder first."""
    work = Path(cfg.get("work_root", Path.home())).expanduser()
    roots = [(name, Path(os.path.realpath(work / rel))) for name, rel in cfg.get("docs", {}).items()]
    return sorted(roots, key=lambda item: len(item[1].parts), reverse=True)


def note(identifier, project=None):
    """A memory note from a path relative to knowledge/, a permalink or a memory:// URL. None for a task copy."""
    rel = str(identifier or "").removeprefix("memory://").replace("\\", "/").strip("/")
    if not rel or rel.startswith(SKIP_NOTES):
        return None
    if project not in (None, BM_PROJECT):
        return {"repo": f"{MEMORY}:{project}", "path": rel, "version": None}
    file = repo_map.KNOWLEDGE / rel
    if not file.is_file() and (repo_map.KNOWLEDGE / f"{rel}.md").is_file():
        rel, file = f"{rel}.md", repo_map.KNOWLEDGE / f"{rel}.md"
    return {"repo": MEMORY, "path": rel, "version": version(file) if file.is_file() else None}


def of_file(raw, cwd, cfg):
    """The note or docs page of a file that the Read tool read, or None."""
    path = Path(raw).expanduser()
    path = Path(os.path.realpath(path if path.is_absolute() else Path(cwd) / path))
    if path.suffix.lower() != ".md":
        return None
    knowledge = Path(os.path.realpath(repo_map.KNOWLEDGE))
    if path.is_relative_to(knowledge):
        return note(path.relative_to(knowledge).as_posix())
    for name, root in docs_roots(cfg):
        if path.is_relative_to(root):
            return {"repo": name, "path": path.relative_to(root).as_posix(), "version": version(path)}
    return None


def result_texts(value):
    """Each text of a tool response; a JSON text is opened (bm_search returns '{"result": "..."}')."""
    for text in finish.texts(value):
        stripped = text.strip()
        if stripped[:1] in ("{", "["):
            try:
                yield from finish.texts(json.loads(stripped))
                continue
            except ValueError:
                pass
        yield text


def search_hits(response):
    paths = []
    for text in result_texts(response):
        for path in SEARCH_LINE.findall(text):
            if path not in paths:
                paths.append(path)
    return paths[:SEARCH_TOP]


def session_project(state, data, cfg):
    """The project key of the session: saved by the start hook, else found once from the folder."""
    if "project" not in state:
        project = repo_map.find_project(data.get("cwd") or os.getcwd(), cfg, {})
        state["project"] = project.key if project else None
    return state["project"]


def begin(data, project_key):
    """SessionStart: keep the project key, so that each read finds it with no git process."""
    session = data.get("session_id")
    if not session:
        return
    with finish.locked(session):
        state = finish.load(session)
        if state.get("project") != project_key:
            state["project"] = project_key
            finish.save(session, state)


def record(data, cfg):
    """PostToolUse. Returns (project key, [(event, fields)]) for the recall log."""
    session, tool, given = data.get("session_id"), data.get("tool_name"), data.get("tool_input") or {}
    if not session or tool not in TOOLS:
        return None, []
    found = search = None
    if tool == BM_SEARCH:
        query = str(given.get("query") or "")
        hits = [h for h in (note(p, given.get("project")) for p in search_hits(data.get("tool_response"))) if h]
        search = {"paths": [h["path"] for h in hits], "versions": [h["version"] for h in hits],
                  "query_hash": hashlib.sha256(query.encode()).hexdigest()[:12], "query_chars": len(query)}
    elif tool == "Read":
        found, via = of_file(given.get("file_path") or "", data.get("cwd") or os.getcwd(), cfg), "file"
    else:
        found, via = note(given.get("identifier"), given.get("project")), "bm"
    if found is None and search is None:
        return None, []                       # not a note or a docs page: no state, no log
    with finish.locked(session):
        state = finish.load(session)
        changed = "project" not in state
        project = session_project(state, data, cfg)
        events = [("search", search)] if search else []
        if found:
            seen, key = state.setdefault("reads", {}), f"{found['repo']}:{found['path']}"
            if key not in seen or seen[key] != found["version"]:
                seen[key], changed = found["version"], True
                events.append(("read", {**found, "via": via, "tool": tool.rsplit("__", 1)[-1]}))
        if changed:
            finish.save(session, state)
    return project, events


def parse_verdicts(args):
    """(by, [(target or None, verdict, reason)]) from the arguments of `verdict`. ValueError on a bad item."""
    by, items, rest = "agent", [], list(args)
    while rest:
        arg = rest.pop(0)
        if arg == "--by" or arg.startswith("--by="):
            by = arg.split("=", 1)[1] if "=" in arg else (rest.pop(0) if rest else "")
            continue
        if "=" in arg:
            target, _, right = arg.partition("=")
            verdict, _, reason = right.partition(":")
            verdict = verdict.strip().lower()
        elif arg.lower().startswith("missing:"):
            target, verdict, reason = None, "missing", arg.split(":", 1)[1]
        else:
            raise ValueError(f"not PATH=VERDICT or missing:<topic>: {arg[:60]}")
        reason = " ".join(reason.split())[:REASON_MAX]
        if target is not None and (not target.strip() or verdict not in VERDICTS):
            raise ValueError(f"the verdict must be one of {', '.join(VERDICTS)}: {arg[:60]}")
        if verdict in NEEDS_REASON + ("missing",) and not reason:
            raise ValueError(f"{verdict} needs a reason in one line: {arg[:60]}")
        items.append((target.strip() if target else None, verdict, reason))
    if by not in ("agent", "owner"):
        raise ValueError("--by is agent or owner")
    if not items:
        raise ValueError("no verdict given")
    return by, items


def parse_fixes(args):
    """[(target, step)] from the arguments of `fix`. ValueError on a bad item."""
    items = []
    for arg in args:
        target, eq, step = arg.partition("=")
        step = step.strip().lower()
        if not eq or not target.strip() or step not in FIX_STEPS:
            raise ValueError(f"not PATH=STEP with a step of {', '.join(FIX_STEPS)}: {arg[:60]}")
        items.append((target.strip(), step))
    if not items:
        raise ValueError("no fix step given")
    return items


def verdict_args(command, pattern=VERDICT_CMD):
    """The arguments of a `scrat hook verdict` (or, with FIX_CMD, `fix`) command line, or None."""
    match = pattern.search(command or "")
    if not match:
        return None
    try:
        lex = shlex.shlex(match.group(1), posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        args = []
        for token in lex:
            if token in SHELL_STOP:
                break
            args.append(token)
        return args
    except ValueError:
        return None


def split_key(key):
    """'repo:path' of the session state: (repo, path). A path has no colon."""
    repo, _, path = key.rpartition(":")
    return repo, path


def resolve(target, seen, data, cfg):
    """(state key, repo, path, version) of a verdict target: a path that the session read, a memory note path,
    'DOCS-KEY:path', or a file path."""
    text = target.replace("\\", "/").removeprefix("memory://").strip()
    rel = text.strip("/")
    for key in (rel, f"{MEMORY}:{rel}", f"{MEMORY}:{rel}.md"):
        if key in seen:
            return (key, *split_key(key), seen[key])
    found = None
    if os.path.isabs(text) or text.startswith("~"):
        found = of_file(text, data.get("cwd") or os.getcwd(), cfg)
    else:
        name, colon, page = rel.partition(":")
        roots = dict(docs_roots(cfg))
        if colon and name in roots:
            found = {"repo": name, "path": page.strip("/"), "version": version(roots[name] / page.strip("/"))}
    found = found or note(rel.removeprefix(f"{MEMORY}:"))
    if not found:
        return None
    key = f"{found['repo']}:{found['path']}"
    return key, found["repo"], found["path"], seen.get(key, found["version"])


def record_verdicts(data, cfg):
    """PostToolUse of Bash: the verdict events of a `scrat hook verdict` command. (project key, events)."""
    session = data.get("session_id")
    args = verdict_args((data.get("tool_input") or {}).get("command"))
    if not session or args is None:
        return None, []
    try:
        by, items = parse_verdicts(args)
    except ValueError:
        return None, []
    with finish.locked(session):
        state = finish.load(session)
        project = session_project(state, data, cfg)
        seen, judged, events = state.get("reads", {}), state.setdefault("judged", {}), []
        for target, verdict, reason in items:
            if target is None:
                events.append(("verdict", {"repo": None, "path": None, "version": None, "verdict": verdict,
                                           "by": by, "reason": reason}))
                continue
            found = resolve(target, seen, data, cfg)
            if found is None:
                continue
            key, repo, path, ver = found
            judged[key] = ver
            events.append(("verdict", {"repo": repo, "path": path, "version": ver, "verdict": verdict, "by": by,
                                       "reason": reason}))
        finish.save(session, state)
    return project, events


def current_version(repo, path, cfg):
    """The version of the file as it is now: a memory note under knowledge/, or a page of a docs checkout."""
    if repo == MEMORY:
        return version(repo_map.KNOWLEDGE / path)
    root = dict(docs_roots(cfg)).get(repo)
    return version(root / path) if root else None


def kept_evidence(repo, path, cfg):
    """The hash of the evidence that the owner kept the note against (notes_retire): new evidence opens it again."""
    if repo != MEMORY:
        return {}
    from . import notes_retire
    found = next((c for c in notes_retire.plan(cfg, repo_map.ROOT)[0] if c.path == path), None)
    return {"evidence": found.fingerprint()} if found else {}


def record_fixes(data, cfg):
    """PostToolUse of Bash: the fix events of a `scrat hook fix` command. (project key, events)."""
    session = data.get("session_id")
    args = verdict_args((data.get("tool_input") or {}).get("command"), FIX_CMD)
    if not session or args is None:
        return None, []
    try:
        items = parse_fixes(args)
    except ValueError:
        return None, []
    with finish.locked(session):
        state = finish.load(session)
        project = session_project(state, data, cfg)
        seen, events = state.get("reads", {}), []
        for target, step in items:
            found = resolve(target, seen, data, cfg)
            if found is None:
                continue
            key, repo, path, _ = found
            events.append(("fix", {"repo": repo, "path": path, "step": step, "before": seen.get(key),
                                   "after": current_version(repo, path, cfg), "way": "a",
                                   "by": "agent" if step == "fixed" else "owner",
                                   **(kept_evidence(repo, path, cfg) if step == "kept" else {})}))
        finish.save(session, state)
    return project, events


def unjudged(state):
    """The paths that the session read with no verdict at the version read, in the form that `verdict` takes."""
    judged = state.get("judged", {})
    out = []
    for key, ver in state.get("reads", {}).items():
        if key not in judged or judged[key] != ver:
            repo, path = split_key(key)
            out.append(path if repo == MEMORY else key)
    return out
