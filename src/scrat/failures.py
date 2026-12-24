"""Failure rules, the hook side: note a failed shell command, pair it with its fix, and act on the approved rules.

- failure (PostToolUseFailure): the failed command becomes a shape (command_shape.py) and an error class. The hook drops
  the command and the error text: no log row and no state file holds them. A `hint` rule that matches gives its fix
  to the agent.
- success (PostToolUse): exit code 0 can hide a failure, such as `ls *.x | head`: an error line of the shell itself in the
  output counts as a failure too (`hidden` in the row). Else a shell command that works, within PAIR_WITHIN commands after the failure, closes the pair when
  it runs the same program in another shape, or the same arguments with another program.
- guard (PreToolUse): a `deny` rule that matches refuses the command and names the fix. The commands that write rules
  ask the owner.
Rows go to logs/failures/DEVICE/YYYY-MM.jsonl: `failure` (shape, class), `pair` (failed, fixed, class) and `rule_hit` (rule,
action). The rules live in agents/tool-rules.toml of the notes repo; rules.py lists the candidates and writes the file.
Standard library only, files only.
"""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import tomllib

from . import command_shape as cs
from . import finish
from . import recall_report
from . import repo_map
from . import secret_guard

SHELL_TOOLS = secret_guard.SHELL_TOOLS
PAIR_WITHIN = 3
MATCH_LIMIT = 2000                  # characters of one simple command that a rule reads
ACTIONS = ("deny", "hint")
SYSTEMS = {"mac": "darwin", "windows": "win32", "linux": "linux"}
QUIET = {"cd", "echo", "export", "set", "source", "printf", "true", "exit", "read", "eval", "type"}
PROBE = {"ls", "find", "stat", "cat", "head", "tail", "readlink", "realpath"}
CLASSES = [(name, re.compile(pattern, re.I | re.M)) for name, pattern in (
    ("command-not-found", r"command not found|is not recognized as|^\S*sh: .*: not found$"),
    ("no-match", r"no matches found: "),
    ("unknown-option", r"(?:illegal|invalid|unrecognized|unknown|unexpected|no such) (?:option|argument|flag|command(?! code))|"
                       r"unrecognized arguments"),
    ("syntax", r"syntax error|parse error|bad substitution|unexpected (?:token|end of file|EOF)|invalid command code|unmatched|unterminated"),
    ("permission", r"permission denied|operation not permitted|access is denied"),
    ("file-not-found", r"no such file or directory|cannot find (?:the )?(?:path|file)|not a directory"),
    ("network", r"could not resolve host|connection (?:refused|reset|timed out)|network is unreachable"),
)]
PATTERNS = ("command-not-found", "no-match", "unknown-option", "syntax")      # the classes that can become a rule
SHELL_SAYS = re.compile(r"(?:\(eval\)|zsh|(?:/\S*/)?(?:ba|z|da)?sh)(?::(?:line )?\s*\d+)?: |.* is not recognized as ")
HIDDEN = re.compile(r"^\(eval\):\d+: (?:no matches found|command not found): .*$", re.M)
GENERIC = re.compile(r"(?:error|fatal)(?:\[\w+\])?: ", re.I)
MISSING = re.compile(r"command not found: (\S+)|(?:^|: )([\w.+-]+): (?:command )?not found$|'([^']+)' is not recognized|"
                     r"The term '([^']+)' is not recognized", re.M)
NAMED = re.compile(r"^(?:\S+:\d+: |\S*sh: (?:line \d+: )?)?(?:\S*/)?([\w.+-]+): ", re.M)
RULE_WRITE = re.compile(finish.command(r"rules\.py\b", r"rules")
                        + r"\s+(?:accept|reject|add|keep|remove)\b[^\n;&|]*\s--apply\b")


def this_system():
    return next((name for name, key in SYSTEMS.items() if key == sys.platform), "other")


# ---- the log and the rules file -------------------------------------------------------------------------------------

def log_dir():
    """logs/failures/, next to logs/recall/."""
    return recall_report.log_dir().parent / "failures"


def write(local, session, event, now=None, **fields):
    now, device = now or datetime.now().astimezone(), repo_map.device_name(local)
    folder = log_dir() / device
    folder.mkdir(parents=True, exist_ok=True)
    row = {"time": now.isoformat(timespec="seconds"), "device": device, "os": this_system(),
           "session": finish.state_path(session).stem[:12], "event": event, **fields}
    with open(folder / f"{now:%Y-%m}.jsonl", "a", encoding="utf-8") as out:
        out.write(json.dumps(row, ensure_ascii=False) + "\n")


def rules_file():
    return repo_map.ROOT / "agents" / "tool-rules.toml"


def problems_of(rule):
    """What is wrong with one rule: [] when it is good."""
    out = [f"no {key}" for key in ("id", "match", "fix") if not isinstance(rule.get(key), str) or not rule[key].strip()]
    if rule.get("action") not in ACTIONS:
        out.append("action is deny or hint")
    systems = rule.get("os", [])
    if not isinstance(systems, list) or any(s not in SYSTEMS for s in systems):
        out.append("os is a list of " + ", ".join(SYSTEMS))
    if rule.get("class") is not None and (rule["class"] not in PATTERNS or rule.get("action") != "hint"):
        out.append("class is for a hint rule, one of " + ", ".join(PATTERNS))
    try:
        if isinstance(rule.get("match"), str) and re.match(rule["match"], ""):
            out.append("match fits an empty command, so it fits each command")
    except re.error as error:
        out.append(f"match is not a regular expression ({error})")
    return out


def load_rules(path=None):
    """(the tables of the rules file, the good rules). A missing file has no rules; a bad rule is left out."""
    path = Path(path or rules_file())
    if not path.is_file():
        return {}, []
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return data, [r for r in data.get("rule", []) if isinstance(r, dict) and not problems_of(r)]


def matching(command, tool, action, rules, system=None, kind=None):
    """The first rule of this action that matches the start of a simple command, or None. `kind`: the error class."""
    system = system or this_system()
    mine = [r for r in rules if r["action"] == action and system in (r.get("os") or [system])
            and r.get("class") in (None, kind)]
    for part in cs.segments(command, tool) if mine else []:
        for rule in mine:
            if re.match(rule["match"], part.text[:MATCH_LIMIT]):
                return rule
    return None


# ---- one failure and its fix ----------------------------------------------------------------------------------------

def exit_code(error):
    match = re.match(r"\s*Exit code (\d+)", error)
    return int(match.group(1)) if match else None


def evidence(error, names):
    """The lines that a shell or a program wrote about an error. A failed command also prints normal output, such as
    a file that has the word "usage" in it: that output shows no error class."""
    lines, out = error.split("\n")[1:], []
    for i, line in enumerate(lines):
        named = NAMED.match(line)
        if SHELL_SAYS.match(line) or GENERIC.match(line) or (named and named.group(1) in names):
            out += lines[i:i + 2]                       # BSD sed breaks its message into two lines
    return "\n".join(out)


def error_class(text):
    return next((name for name, pattern in CLASSES if pattern.search(text)), "other")


def private(command, cfg):
    """True for a command that names credentials: the credentials guard owns it, and nothing about it is kept."""
    return bool(re.search(secret_guard.CMD, command, re.I) or secret_guard.key_words(cfg).search(command)
                or re.search(r"\b(?:sops|age)\b", command) or secret_guard.protected(command, secret_guard.patterns(cfg)))


def bare(segment):
    return re.split(r"[\\/]", segment.words[0].strip("\"'"))[-1]


def failed_part(parts, text, kind):
    """The simple command that failed, or None when the error does not show which one."""
    if kind == "command-not-found":
        names = {name for match in MISSING.finditer(text) for name in match.groups() if name}
        return next((p for p in parts if bare(p) in names or p.words[0] in names), None)
    if kind == "no-match":
        return next((p for p in parts if "<glob>" in cs.shape(p)), None)
    real = [p for p in parts if bare(p) not in QUIET]
    names = {match.group(1) for match in NAMED.finditer(text)}
    named = [p for p in real if bare(p) in names]
    if len(named) == 1:
        return named[0]
    return real[0] if len(real) == 1 else None


def describe(command, error, tool="Bash", cfg=None):
    """{"shape", "class"} of a failed command, or None when nothing about it is kept. A failure with no known error
    class, such as a red test run or a grep with no match, is an answer and not a wrong command."""
    if not exit_code(error) or private(command, cfg or {}):
        return None
    parts = cs.segments(command, tool)
    text = evidence(error, {bare(p) for p in parts})
    kind = error_class(text)
    part = failed_part(parts, text, kind) if kind != "other" else None
    if part is None or (bare(part) in PROBE and kind == "file-not-found"):
        return None
    return {"shape": cs.shape(part), "class": kind}


def group_of(kind, shape):
    """The key of a candidate: the error class and the program. A glob with no match is an error of the shell, so its
    key has no program. None: a wrong path or a network fault is no pattern, and an unknown program has no name."""
    name = shape.split(" ")[0]
    if kind == "no-match":
        return kind
    return f"{kind} {name}" if kind in PATTERNS and not name.startswith("<") else None


def fixed_shape(failed, command, tool="Bash"):
    """(True, shape) when the command fixes the failed shape, (True, None) when the same shape works now (only a
    value was wrong), else (False, None)."""
    name, _, rest = failed["shape"].partition(" ")
    shapes = [cs.shape(part) for part in cs.segments(command, tool)]
    if failed["shape"] in shapes:
        return True, None
    if failed["class"] == "command-not-found":
        swap = next((s for s in shapes if rest and s.split(" ")[0] != name and s.endswith(" " + rest)), None)
        return (True, swap) if swap else (False, None)
    same = next((s for s in shapes if s.split(" ")[0] == name and not name.startswith("<")), None)
    return (True, same) if same else (False, None)


# ---- the hooks ------------------------------------------------------------------------------------------------------

def note_failure(data, cfg, local, error, event, hidden=False):
    """Log one failure, keep it as the open failure of the session, and give the fix of a hint rule."""
    session, tool = data["session_id"], data.get("tool_name")
    command = str((data.get("tool_input") or {}).get("command", ""))
    found = describe(command, error, tool, cfg)
    with finish.locked(session):
        state = finish.load(session)
        if state.pop("failed", None) or found:
            if found and group_of(found["class"], found["shape"]):
                state["failed"] = {**found, "left": PAIR_WITHIN}
            finish.save(session, state)
    if found:
        write(local, session, "failure", shape=found["shape"], **{"class": found["class"]},
              **({"hidden": True} if hidden else {}))
    if private(command, cfg):
        return None
    names = {bare(part) for part in cs.segments(command, tool)}
    rule = matching(command, tool, "hint", load_rules()[1], kind=error_class(evidence(error, names)))
    if not rule:
        return None
    write(local, session, "rule_hit", rule=rule["id"], action="hint")
    return {"hookSpecificOutput": {"hookEventName": event,
                                   "additionalContext": f"scrat failure rule {rule['id']}: {rule['fix']}"}}


def failure(data, cfg, local):
    """PostToolUseFailure. Returns the hook output with the fix of a hint rule, or None."""
    error = str(data.get("error") or "")
    if not data.get("session_id") or data.get("tool_name") not in SHELL_TOOLS or data.get("is_interrupt") \
            or not exit_code(error):
        return None
    return note_failure(data, cfg, local, error, "PostToolUseFailure")


def hidden_error(response):
    """The shell's own error lines in the output of a command with exit code 0: `| head` or `;` hides the failure."""
    text = "\n".join(str(response.get(k) or "") for k in ("stdout", "stderr")) if isinstance(response, dict) else ""
    return "\n".join(HIDDEN.findall(text))


def success(data, cfg, local):
    """PostToolUse of a shell command: a hidden failure counts as a failure (returns the hook output of its hint). Else
    close the open failure of the session, or count one command less."""
    session, tool, response = data.get("session_id"), data.get("tool_name"), data.get("tool_response")
    if not session or tool not in SHELL_TOOLS:
        return None
    if isinstance(response, dict) and (response.get("interrupted") or response.get("backgroundTaskId")):
        return None
    hidden = hidden_error(response)
    if hidden:
        return note_failure(data, cfg, local, f"Exit code 1\n{hidden}", "PostToolUse", hidden=True)
    if "failed" not in finish.load(session):                   # the usual case: no lock, no write
        return None
    command = str((data.get("tool_input") or {}).get("command", ""))
    with finish.locked(session):
        state = finish.load(session)
        failed = state.pop("failed", None)
        if not failed:
            return None
        done, fixed = (False, None) if private(command, cfg) else fixed_shape(failed, command, tool)
        if not done and failed["left"] > 1:
            state["failed"] = {**failed, "left": failed["left"] - 1}
        finish.save(session, state)
    if fixed:
        write(local, session, "pair", failed=failed["shape"], fixed=fixed, **{"class": failed["class"]})
    return None


def guard(data, local):
    """PreToolUse: refuse a command that a deny rule matches, and ask the owner before a rule changes."""
    tool, command = data.get("tool_name"), str((data.get("tool_input") or {}).get("command", ""))
    if tool not in SHELL_TOOLS or not command:
        return None
    if RULE_WRITE.search(command):
        return secret_guard.ask("This command changes the failure rules (agents/tool-rules.toml). A deny rule refuses "
                                "commands on each device: only the owner approves it.")
    rule = matching(command, tool, "deny", load_rules()[1])
    if not rule:
        return None
    write(local, data.get("session_id") or "", "rule_hit", rule=rule["id"], action="deny")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": f"scrat failure rule {rule['id']}: {rule['fix']}"}}
