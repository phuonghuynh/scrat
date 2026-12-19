"""`scrat bench hooks`: the hook behavior benchmark. Standard library only: no Docker, no model, no network.

Each session of hook-sessions.toml runs in a new temp folder: a notes repo with the org acme (a Markdown calendar with
one open task), and three source repos: app and web (remote github.com/acme/..., traced) and tool (no org rule).
Each step goes through the real hook command (`python -m scrat hook EVENT`, the hook JSON on stdin), as Claude Code
runs it. The guard calls run in one more temp folder. Per check: the expected answer and the answer.
Numbers: the correct checks, the missed stops (a block, deny or ask was expected, none came), the false stops (a
block, deny or ask that was not expected), and the time of each hook process (median, p95, and per event).
"""
from collections import defaultdict
from datetime import date, datetime
import json
import os
from pathlib import Path
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tomllib

from . import HERE, ID, append_row, kit_version, machine, percentile

SESSIONS = HERE / "hook-sessions.toml"
STOPS = {"block", "deny", "ask"}
STEP_KEYS = ("edit", "shell", "read", "bash", "run", "stop")
SHARED = """[orgs.acme]
calendar = "knowledge/tasks/acme"

[remotes]
"github.com/acme" = "acme"

[secrets]
protect = ["*/sops/age/keys.txt", "*.agent.env"]

[ssh_guard]
hosts = ["db.example.com"]
max_seconds = 60
"""
REPOS = {"app": ("acme", "https://github.com/acme/app.git"), "web": ("acme", "https://github.com/acme/web.git"),
         "tool": ("other", "https://github.com/someone/tool.git")}
CLEAR = ("SCRAT_MAP", "SCRAT_LOCAL_MAP", "SCRAT_TODAY", "AGENT_MEMORY_MAP", "AGENT_MEMORY_LOCAL_MAP")


def load(path=SESSIONS, today=None):
    """(sessions, guard calls), the active ones. SystemExit with every problem of the file."""
    today = today or date.today()
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    problems, seen = [], set()
    for kind, items in (("session", data.get("session", [])), ("guard", data.get("guard", []))):
        for n, item in enumerate(items, 1):
            iid = item.get("id")
            where = f"{kind} {n} ({iid})"
            if not isinstance(iid, str) or not ID.fullmatch(iid) or iid in seen:
                problems.append(f"{where}: the id is lower-case letters, digits and -, used once")
            seen.add(iid)
            if kind == "guard":
                if item.get("expect") not in ("deny", "ask", "none") or not isinstance(item.get("input"), dict) \
                        or not item.get("tool"):
                    problems.append(f"{where}: tool, input and expect (deny, ask or none)")
                continue
            steps = item.get("steps") or []
            if not any("stop" in s for s in steps):
                problems.append(f"{where}: no stop step")
            for step in steps:
                kinds = [k for k in STEP_KEYS if k in step]
                if len(kinds) != 1:
                    problems.append(f"{where}: a step has one of {', '.join(STEP_KEYS)}: {step}")
                elif kinds == ["stop"] and step["stop"] not in ("block", "pass"):
                    problems.append(f"{where}: stop is block or pass")
                elif kinds[0] in ("edit", "shell", "read") and step[kinds[0]].split("/")[0] not in REPOS:
                    problems.append(f"{where}: a path starts with a repo: {', '.join(REPOS)}")
                elif kinds == ["shell"] and not step.get("command"):
                    problems.append(f"{where}: a shell step has a command")
    if problems:
        raise SystemExit(f"{Path(path).name}:\n" + "\n".join(f"- {p}" for p in problems))
    active = lambda items: [i for i in items if not (isinstance(i.get("retired"), date) and i["retired"] <= today)]
    return active(data.get("session", [])), active(data.get("guard", []))


def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), "-c", "user.email=bench@example.com", "-c", "user.name=bench", *args],
                   check=True, capture_output=True)


class World:
    """One temp folder: the notes repo, the source repos, the state; and the hook calls with their times."""

    def __init__(self, base, today, times):
        self.base, self.today, self.times = Path(base), today, times
        self.home, self.work = self.base / "home", self.base / "work"
        calendar = self.home / "knowledge" / "tasks" / "acme"
        calendar.mkdir(parents=True)
        heading = f"## {today.isoformat()} {('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')[today.weekday()]}"
        (calendar / f"{today:%Y-%m}.md").write_text(f"# acme tasks, {today:%Y-%m}\n\n{heading}\n\n"
                                                    "- [ ] app: Fix the date parser `t-aaaa`\n", encoding="utf-8")
        (self.home / "scrat.toml").write_text(SHARED, encoding="utf-8")
        (self.home / "scrat.local.toml").write_text(f'work_root = "{self.work.as_posix()}"\ndevice = "bench"\n',
                                                    encoding="utf-8")
        for name, (group, remote) in REPOS.items():
            repo = self.repo(name)
            (repo / "src").mkdir(parents=True)
            (repo / ".gitignore").write_text("scratch/\n", encoding="utf-8")
            (repo / "README.md").write_text(f"# {name}\n", encoding="utf-8")
            (repo / "src" / "parser.py").write_text("x = 1\n", encoding="utf-8")
            git(repo, "init", "-q")
            git(repo, "remote", "add", "origin", remote)
            git(repo, "add", ".")
            git(repo, "commit", "-q", "-m", "start")
        self.env = {k: v for k, v in os.environ.items() if k not in CLEAR}
        self.env.update({"SCRAT_HOME": str(self.home), "SCRAT_STATE_DIR": str(self.base / "state"),
                         "SCRAT_LOG_DIR": str(self.base / "logs"), "SCRAT_NO_PULL": "1", "SCRAT_NO_SYNC": "1",
                         "CLAUDE_CONFIG_DIR": str(self.base / "claude"), "PYTHONIOENCODING": "utf-8"})

    def repo(self, name):
        return self.work / REPOS[name][0] / name

    def file(self, rel):
        name, _, path = rel.partition("/")
        return self.repo(name) / path

    def hook(self, event, data):
        """The stdout of one hook process. Its time goes to times[event]."""
        start = time.perf_counter()
        out = subprocess.run([sys.executable, "-m", "scrat", "hook", event], input=json.dumps(data), env=self.env,
                             capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.times[event].append(round((time.perf_counter() - start) * 1000, 1))
        if out.returncode != 0 or out.stderr.strip():
            raise SystemExit(f"scrat hook {event} failed: {out.returncode} {out.stderr.strip()[-300:]}")
        return out.stdout

    def scrat(self, words, cwd):
        return subprocess.run([sys.executable, "-m", "scrat", "--home", str(self.home), *words], cwd=str(cwd),
                              env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=60)


def write(path, text="changed\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def run_session(world, session):
    """[check] of one session: {kind, id, expect, got, ok}."""
    sid, start_in = f"bench-{session['id']}", session.get("cwd", "app")
    world.hook("start", {"session_id": sid, "cwd": str(world.repo(start_in)), "source": "startup"})
    checks, stop_no = [], 0
    for step in session["steps"]:
        cwd = world.repo(step.get("cwd", start_in))
        base = {"session_id": sid, "cwd": str(cwd)}
        if "edit" in step:
            write(world.file(step["edit"]))
            world.hook("record", {**base, "tool_name": "Edit", "tool_input": {"file_path": str(world.file(step["edit"]))},
                                  "tool_response": {"success": True}})
        elif "shell" in step:
            write(world.file(step["shell"]))
            world.hook("record", {**base, "tool_name": "Bash", "tool_input": {"command": step["command"]},
                                  "tool_response": {"stdout": "", "stderr": "", "interrupted": False}})
        elif "read" in step:
            world.hook("record", {**base, "tool_name": "Read", "tool_input": {"file_path": str(world.file(step["read"]))},
                                  "tool_response": {"type": "text"}})
        elif "bash" in step:
            world.hook("record", {**base, "tool_name": "Bash", "tool_input": {"command": step["bash"]},
                                  "tool_response": {"stdout": "", "stderr": "", "interrupted": False}})
        elif "run" in step:
            done = world.scrat(shlex.split(step["run"]), cwd)
            command = f'scrat --home "{world.home.as_posix()}" {step["run"]}'
            world.hook("record", {**base, "tool_name": "Bash", "tool_input": {"command": command},
                                  "tool_response": {"stdout": done.stdout, "stderr": done.stderr, "interrupted": False}})
        else:
            stop_no += 1
            out = world.hook("finish", {**base, "stop_hook_active": bool(step.get("active"))})
            answer = json.loads(out) if out.strip() else {}
            got = "block" if answer.get("decision") == "block" else "pass"
            ok = got == step["stop"] and (got != "block" or step.get("names", "") in answer.get("reason", ""))
            checks.append({"kind": "stop", "id": f"{session['id']}#{stop_no}", "expect": step["stop"], "got": got,
                           "ok": ok})
    return checks


def run_guard(world, call, n):
    data = {"session_id": "bench-guard", "cwd": str(world.repo("app")), "tool_name": call["tool"],
            "tool_input": call["input"], "tool_use_id": f"bench-guard-{n}"}
    out = world.hook("guard", data)
    answer = json.loads(out) if out.strip() else {}
    got = (answer.get("hookSpecificOutput") or {}).get("permissionDecision") or "none"
    return {"kind": "guard", "id": call["id"], "expect": call["expect"], "got": got, "ok": got == call["expect"]}


def totals(checks, times):
    every = [ms for values in times.values() for ms in values]
    return {"sessions": len({c["id"].split("#")[0] for c in checks if c["kind"] == "stop"}),
            "checks": len(checks), "correct": sum(c["ok"] for c in checks),
            "missed": sum(c["expect"] in STOPS and c["got"] not in STOPS for c in checks),
            "false": sum(c["expect"] not in STOPS and c["got"] in STOPS for c in checks),
            "median_ms": round(statistics.median(every), 1) if every else None,
            "p95_ms": percentile(every, 0.95) if every else None,
            "events": {event: round(statistics.median(values), 1) for event, values in sorted(times.items())}}


def report(total, checks, meta):
    stops = sum(c["kind"] == "stop" for c in checks)
    lines = [f"# Hook behavior: {meta['time']}, scrat {meta['kit']}, {meta['machine']}",
             f"{total['sessions']} sessions with {stops} stop checks, and {total['checks'] - stops} guard calls: "
             f"{total['correct']} of {total['checks']} correct; {total['missed']} missed stops, {total['false']} false "
             "stops.",
             f"Hook time (one process for each call, as Claude Code starts it): median {total['median_ms']} ms, p95 "
             f"{total['p95_ms']} ms; medians: " + ", ".join(f"{e} {ms} ms" for e, ms in total["events"].items()) + "."]
    wrong = [c for c in checks if not c["ok"]]
    lines += [f"- {c['kind']} {c['id']}: expected {c['expect']}, got {c['got']}" for c in wrong] or ["Each check is "
                                                                                                    "correct."]
    return "\n".join(lines)


def run(results=None, note="", keep=False, dry_run=False, today=None):
    """Run the hook behavior benchmark. Returns (the report text, the totals)."""
    today = today or date.today()
    sessions, guards = load(today=today)
    if dry_run:
        stops = sum("stop" in s for session in sessions for s in session["steps"])
        return (f"Hook behavior: {len(sessions)} sessions with {stops} stop checks, and {len(guards)} guard calls. No Docker, "
                "no network."), None
    base, times, checks = Path(tempfile.mkdtemp(prefix="scrat-hooks-")), defaultdict(list), []
    try:
        for n, session in enumerate(sessions):
            checks += run_session(World(base / f"s{n:02d}", today, times), session)
        world = World(base / "guard", today, times)
        checks += [run_guard(world, call, n) for n, call in enumerate(guards)]
    finally:
        if keep:
            print(f"Kept: {base}")
        else:
            shutil.rmtree(base, ignore_errors=True)
    total = totals(checks, times)
    meta = {"time": datetime.now().strftime("%Y-%m-%d %H:%M"), "kit": kit_version(), "machine": machine()}
    if results:
        append_row(results, "hooks", [meta["time"], meta["kit"], meta["machine"], total["sessions"], total["checks"],
                                   f"{total['correct']}/{total['checks']}", total["missed"], total["false"],
                                   f"{total['median_ms']} / {total['p95_ms']} ms", note])
    return report(total, checks, meta), total
