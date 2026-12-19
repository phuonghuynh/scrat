"""PreToolUse guard for credentials. Standard library only.

A second net behind the rules, not a security boundary: a command can still hide what it reads.
- `scrat creds run` and `scrat creds key-setup`: ask the owner (one approval for each run). The older form
  `creds.py ...` of agent-memory counts too.
- `scrat creds run` of names with a day grant for this session (creds_grants.py): no prompt from the guard, only a
  one-line notice; Claude Code's other permission rules still decide. `scrat creds run --today`: the prompt also
  offers the day grant.
- Refuse: sops other than encrypt or help, age decryption, `scrat creds add` and the key-store commands, and any
  command, Read, Grep or edit that names a protected file (the plain-text creds, the age key files and the
  grants file) or the age key variables.
The protected names come from `protect` in the [secrets] table of scrat.toml (fnmatch patterns); the grants
file is always protected. The key-store service name comes from `key_service` (default scrat-sops).
"""
import fnmatch
from pathlib import Path
import re

from . import creds_grants as grants

PROTECT = ["*/sops/age/keys.txt"]               # the default age key file; scrat.toml adds your own names
KEY_SERVICE = "scrat-sops"
CMD = r"(?:creds\.py[\"']?|scrat(?:\.exe)?[\"']?(?:\s+--home\s+(?:\"[^\"]*\"|'[^']*'|\S+))?\s+creds)"
SHELL_TOOLS = ("Bash", "PowerShell")
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
SOPS = re.compile(r"(?:^|[\s;&|(])(?:\S*[\\/])?sops(?:\.exe)?(?=\s|$)"
                  r"(?!\s+(?:encrypt|-e|--encrypt|--version|-v|--help|-h|help|filestatus)(?:\s|$))", re.I)
AGE_DECRYPT = re.compile(r"(?:^|[\s;&|(])(?:\S*[\\/])?age(?:\.exe)?\s(?:[^;&|]*\s)?(?:-d|--decrypt|-i|--identity)\b")
def key_words(cfg):
    service = re.escape(cfg.get("secrets", {}).get("key_service", KEY_SERVICE))
    return re.compile(rf"AGE-SECRET-KEY|SOPS_AGE_KEY|{service}|{CMD}\s+key-(?:import|remove|cmd)", re.I)

PERSON_ONLY = re.compile(CMD + r"\s+add\b", re.I)          # re.I: scrat.EXE on Windows
RUN = re.compile(CMD + r"\s+run(?=\s|$)", re.I)
KEY_SETUP = re.compile(CMD + r"\s+key-setup\b", re.I)     # changes the owner's environment: ask each time
# One git command, not chained, whose sub-command prints no file content: it may name a protected file.
GIT_NAMES_ONLY = re.compile(r"^\s*git(?:\s+-[Cc]\s+\S+)*\s+(?:add|status|ls-files|check-ignore|rm|mv|commit)\b[^;&|<>`$]*$")


def patterns(cfg):
    return [*cfg.get("secrets", {}).get("protect", PROTECT), grants.PROTECT]


def ask(reason):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                   "permissionDecisionReason": reason}}


def run_calls(command):
    """(names, today) for each `scrat creds run` in a command. names is None when the guard cannot read them."""
    calls = []
    for match in RUN.finditer(command):
        part = re.match(r"\s+(.*?)\s--(?=\s|$)", command[match.end():], re.S)
        words = [w.strip("\"'") for w in part.group(1).split()] if part else []
        names = [n for w in words if w != grants.TODAY for n in w.split(",") if n]
        readable = bool(names) and all(grants.NAME.fullmatch(n) for n in names)
        calls.append((names if readable else None, grants.TODAY in words))
    return calls


def run_decision(data, calls):
    """No prompt for names with a day grant of this session; else ask, with the day grant for `--today`."""
    names = sorted({n for found, _ in calls for n in found or []})
    label = ", ".join(names) or "a name the guard cannot read"
    readable = all(found for found, _ in calls)
    session, now = grants.session_key(data.get("session_id")), grants.now_here()
    if readable and set(names) <= grants.granted(session, now):
        try:
            grants.log("used", names, session, now)
        except OSError:
            pass
        return {"systemMessage": f"Credential use: {label}, with your day grant until 23:59. "
                                 "End it: scrat creds grants --revoke"}
    key = data.get("tool_use_id")
    if readable and session and key and any(today for _, today in calls):
        try:
            grants.ask_mark(key, session, names, now)
            return ask(f"Credential use: {label}. Approve this run AND a day grant: in this session, no more "
                       f"credential prompts for {label} until 23:59 today (your other permission rules still "
                       "apply). For this run only, deny and tell the agent.")
        except OSError:
            pass
    return ask(f"Credential use: {label}. Approve this one run. For no more prompts for {label} until 23:59, answer "
               "No and tell the agent: day grant.")


def protected(text, globs):
    """The first protected pattern that a path or a word of a command matches, or None."""
    for word in re.split(r"[\s\"'`;&|()<>=,:]+", text.replace("\\", "/")):
        word = word.rstrip("/")
        if not word:
            continue
        for glob in globs:
            if fnmatch.fnmatch(word.lower(), glob.lower()) or fnmatch.fnmatch(word.lower(), "*/" + glob.lower()):
                return glob
    return None


def folder_holds(folder, globs):
    """True when a folder that Grep searches holds a protected file at its top level."""
    try:
        path = Path(folder)
        return path.is_dir() and any(fnmatch.fnmatch(child.name.lower(), g.lower()) for child in path.iterdir()
                                     for g in globs if "/" not in g)
    except OSError:
        return False


def decide(data, cfg):
    """A PreToolUse hook output, or None to let the call through to the normal permission rules."""
    tool, given = data.get("tool_name", ""), data.get("tool_input") or {}
    globs = patterns(cfg)
    reason = None
    if tool in SHELL_TOOLS:
        command = str(given.get("command", ""))
        if key_words(cfg).search(command):
            reason = "The command names the age key or the key-store commands. Only the owner runs these."
        elif PERSON_ONLY.search(command):
            reason = "scrat creds add is for a person in a terminal: tell the owner or the dev to run it."
        elif SOPS.search(command):
            reason = "Do not run sops to decrypt or edit. Use scrat creds run NAME -- COMMAND."
        elif AGE_DECRYPT.search(command):
            reason = "Do not decrypt with age. Use scrat creds run NAME -- COMMAND."
        elif not GIT_NAMES_ONLY.match(command) and (hit := protected(command, globs)):
            reason = f"The command names a protected credentials file ({hit}). Only the owner reads it."
        elif KEY_SETUP.search(command):
            return ask("scrat creds key-setup changes your user environment (SOPS key command). Approve once.")
        elif (calls := run_calls(command)):
            return run_decision(data, calls)
    elif tool in ("Read", "Grep", *EDIT_TOOLS):
        target = str(given.get("file_path") or given.get("notebook_path") or given.get("path") or "")
        hit = protected(target, globs) if target else None
        if hit:
            reason = f"{target} is a protected credentials file ({hit}). Only the owner reads or changes it."
        elif tool == "Grep" and folder_holds(target or data.get("cwd") or ".", globs):
            reason = "This folder holds a protected credentials file. Search a narrower path, or ask the owner."
    if reason:
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": reason}}
    return None
