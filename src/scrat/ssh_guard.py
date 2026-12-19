"""PreToolUse guard for SSH to the guarded prod hosts. Standard library only.

A second net behind your SSH rules (read-only by default, short commands), not a security boundary: a command
can still hide what it does.
- An SSH call to a guarded host may run read commands only. Each part of the remote command list starts with
  `timeout`, at most `max_seconds`. Database reads use psql with `default_transaction_read_only=on` and show
  the SQL: in `-c` or in a heredoc.
- For anything else the guard asks the developer and gives the reasons: a change, a command that is not on
  the read list, no or a long `timeout`, a terminal, a port forward or a file copy.
- A read goes on to the normal permission rules. `scrat creds ssh NAME -- CMD` (or `creds.py ssh`) for a guarded
  NAME gets the same check (the helper adds the timeout itself), and this guard asks for each run of it: it uses a credential.
The hosts, the credential names and the time limit come from the [ssh_guard] table of scrat.toml. With no hosts,
the guard checks nothing.
"""
import fnmatch
import re
import shlex
import subprocess

HOSTS = []                    # scrat.toml gives the hosts
CREDS = []
MAX_SECONDS = 60
SHELL_TOOLS = ("Bash", "PowerShell")
PUNCT = "();<>|&\n"
ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
HEREDOC = re.compile(r"(?<!<)<<(?!<)-?[ \t]*(['\"]?)([A-Za-z_][\w.-]*)\1")
SSH_WORD = re.compile(r"(?<![\w-])(?:ssh|scp|sftp|rsync)(?![\w-])", re.I)
COPY = {"scp", "sftp", "rsync"}
SSH_VALUE = set("BbcDEeFIiJLlmOoPpQRSWw")               # ssh options that take a value
SSH_BAD_FLAGS = {"t": "-t opens a terminal", "N": "-N runs no command", "f": "-f goes to the background",
                 "L": "-L forwards a port", "R": "-R forwards a port", "D": "-D forwards a port",
                 "W": "-W forwards stdio", "s": "-s starts a subsystem", "M": "-M opens a master connection"}
SSH_BAD_OPTION = re.compile(r"(RemoteCommand|RequestTTY|LocalForward|RemoteForward|DynamicForward|ControlMaster|"
                            r"SessionType)\s*[= ]", re.I)
WRAPPERS = {"sudo", "nice", "nohup", "command", "exec", "env", "time"}
TIMEOUT_VALUE = {"-k", "-s", "--kill-after", "--signal"}

SIMPLE = {"cat", "head", "grep", "egrep", "fgrep", "zgrep", "zcat", "wc", "cut", "tr", "column", "jq", "ls", "stat",
          "df", "du", "free", "uptime", "date", "hostname", "whoami", "id", "uname", "nproc", "lsblk", "findmnt",
          "ps", "ss", "echo", "printf", "true", "which", "pg_isready", "lscpu", "vmstat", "w", "who", "file",
          "basename", "dirname", "realpath", "readlink", "test", "["}
SECRET_FILES = ["*.env", ".env", ".env.*", "*.pem", "*.key", "*id_rsa*", "*id_ed25519*", "*id_ecdsa*", "shadow",
                "environ", "*.enc.*", "*credentials*", "*secret*", "*pgpass*", "*netrc*", "*token*", "*password*",
                "*.p12", "*.pfx"]
SYSTEMCTL_READ = {"", "status", "is-active", "is-enabled", "is-failed", "list-units", "list-timers",
                  "list-unit-files", "list-sockets", "show", "cat"}
JOURNAL_BAD = ("--follow", "--vacuum", "--rotate", "--flush", "--sync", "--relinquish-var", "--smart-relinquish-var",
               "--setup-keys", "--update-catalog", "--cursor-file")
IP_OBJECTS = {"addr", "address", "a", "route", "r", "link", "l", "neigh", "n", "rule"}
FIND_BAD = {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"}
DOCKER_VALUE = {"-H", "--host", "--context", "-c", "--config", "-l", "--log-level"}
COMPOSE_VALUE = {"-f", "--file", "-p", "--project-name", "--env-file", "--profile", "--project-directory",
                 "--ansi", "--progress", "--parallel"}
DOCKER_READ = {"ps", "images", "version", "info", "port", "top", "diff", "history", "logs", "stats", "inspect",
               "exec"}
DOCKER_GROUPS = {"container": {"ls", "list", "ps", "logs", "inspect", "stats", "top", "port", "diff", "exec"},
                 "image": {"ls", "list", "history", "inspect"}, "volume": {"ls", "list", "inspect"},
                 "network": {"ls", "list", "inspect"}, "system": {"df", "info"},
                 "compose": {"ps", "ls", "images", "top", "logs", "version"}}
EXEC_VALUE = {"-e", "--env", "-u", "--user", "-w", "--workdir", "--env-file", "--detach-keys"}
READ_ONLY = re.compile(r"^PGOPTIONS=.*default_transaction_read_only\s*=\s*(?:on|true|yes|1)\b", re.I)
SQL_UNLOCK = re.compile(r"read\s+write|transaction_read_only|session\s+authorization|\bset\s+role\b", re.I)
SQL_WRITE = re.compile(r"\b(?:insert|update|delete|merge|truncate|alter|create|drop|grant|revoke|comment\s+on|"
                       r"refresh|vacuum|cluster|reindex|checkpoint|copy|lock|listen|notify|prepare\s+transaction|"
                       r"security\s+label|import\s+foreign|discard|load|do|call)\b", re.I)
SQL_SIDE = re.compile(r"\b(?:pg_terminate_backend|pg_cancel_backend|pg_reload_conf|pg_rotate_logfile|pg_switch_wal|"
                      r"pg_promote|pg_create_\w+|pg_drop_\w+|pg_stat_reset\w*|pg_advisory\w*|lo_import|lo_export|"
                      r"lo_unlink|lo_\w*write\w*|pg_file_\w+|pg_read_\w+|dblink\w*|set_config|setval|nextval|"
                      r"pg_notify|pg_sleep\w*|pg_log_backend_memory_contexts)\b", re.I)
META = re.compile(r"(?:^|\s)\\([!a-zA-Z_]+)(?:[ \t]+(\S+))?", re.M)
META_BAD = {"!", "o", "out", "w", "write", "copy", "cd", "setenv", "i", "include", "ir", "include_relative",
            "lo_export", "lo_import", "lo_unlink", "e", "edit", "ef", "ev", "c", "connect", "watch", "s", "gexec"}


def basename(word):
    return word.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower().removesuffix(".exe")


def tokens(text):
    """Shell words and operators of text, or None when a quote does not close."""
    lex = shlex.shlex(text.replace("\\\n", " "), posix=True, punctuation_chars=PUNCT)
    lex.whitespace, lex.commenters, lex.whitespace_split = " \t\r", "", True
    try:
        return list(lex)
    except ValueError:
        return None


def kind(token):
    if not token or any(c not in PUNCT for c in token):
        return "word"
    bare = token.strip("\n")
    if "(" in bare or ")" in bare:
        return "sep"
    if bare.startswith("<<<"):
        return "herestring"
    if bare.startswith("<<"):
        return "heredoc"
    if bare.startswith("<"):
        return "in"
    if bare.startswith(">") or bare.startswith("&>"):
        return "out"
    if bare in ("|", "|&"):
        return "pipe"
    return "bg" if bare == "&" else "sep"


def split_heredocs(text):
    """(the text without the heredoc bodies, the bodies in order)."""
    kept, bodies, pending = [], [], []
    for line in text.split("\n"):
        if pending:
            delimiter, tabs, body = pending[0]
            if (line.lstrip("\t") if tabs else line) == delimiter:
                bodies.append("\n".join(body))
                pending.pop(0)
            else:
                body.append(line)
            continue
        kept.append(line)
        for match in HEREDOC.finditer(line):
            pending.append((match.group(2), match.group(0).startswith("<<-"), []))
    bodies.extend("\n".join(body) for _, _, body in pending)
    return "\n".join(kept), bodies


def commands(toks, bodies=()):
    """Simple commands: words, the redirects, and where stdin comes from."""
    def new(piped):
        return {"words": [], "piped": piped, "out": [], "in": [], "stdin": None, "bg": False}
    out, cur, i, body = [], new(False), 0, iter(bodies)
    while i < len(toks):
        token, what = toks[i], kind(toks[i])
        if what == "word":
            cur["words"].append(token)
        elif what in ("out", "in", "heredoc", "herestring"):
            if cur["words"] and cur["words"][-1].isdigit():      # the fd of 2>&1
                cur["words"].pop()
            target = toks[i + 1] if i + 1 < len(toks) and kind(toks[i + 1]) == "word" else ""
            i += 1 if target else 0
            if what == "heredoc":
                cur["stdin"] = next(body, "")
            elif what == "herestring":
                cur["stdin"] = target
            else:
                cur[what].append((token.strip("\n"), target))
        else:
            cur["bg"] = what == "bg"
            out.append(cur)
            cur = new(what == "pipe")
        i += 1
    out.append(cur)
    return [c for c in out if c["words"] or c["out"] or c["in"] or c["stdin"] is not None]


def command_word(words):
    """The index of the program in words, after VAR=value, timeout and sudo-like wrappers; or None."""
    i = 0
    while i < len(words):
        name = basename(words[i])
        if ASSIGN.match(words[i]):
            i += 1
        elif name in ("timeout", "gtimeout"):
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in TIMEOUT_VALUE else 1
            i += 1
        elif name in WRAPPERS:
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 1
        else:
            return i
    return None


def duration(word):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([smhd]?)", word)
    return float(match.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[match.group(2)] if match else None


def strip_prefix(words):
    """(the program and its arguments, the VAR=value words, the shortest timeout in seconds or None)."""
    env, seconds, i = [], None, 0
    while i < len(words):
        word = words[i]
        if ASSIGN.match(word):
            env.append(word)
            i += 1
        elif word == "sudo":
            i += 1
            while i < len(words) and words[i] in ("-n", "--non-interactive"):
                i += 1
        elif word == "timeout":
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in TIMEOUT_VALUE else 1
            value = duration(words[i]) if i < len(words) else None
            if value is None:
                return words[i:], env, None
            seconds = value if seconds is None else min(seconds, value)
            i += 1
        else:
            break
    return words[i:], env, seconds


def secret_file(arg):
    if arg.startswith("-") or ("/" not in arg and "." not in arg):
        return False
    name = basename(arg)
    return any(fnmatch.fnmatch(name, glob) for glob in SECRET_FILES)


def short_flags(arg):
    """The letters of a short-option cluster such as -tf, else an empty set."""
    return set(arg[1:]) if re.fullmatch(r"-[A-Za-z0-9]+", arg) else set()


def sql_problems(sql):
    text = re.sub(r"--[^\n]*|/\*[\s\S]*?\*/", " ", sql)
    text = re.sub(r"\$(\w*)\$[\s\S]*?\$\1\$", "''", text)
    text = re.sub(r"'(?:[^']|'')*'", "''", text)
    problems = []
    if SQL_UNLOCK.search(text):
        problems.append("the SQL turns off the read-only mode")
    if (match := SQL_WRITE.search(text)):
        problems.append(f"the SQL writes ({match.group(0).upper()})")
    if (match := SQL_SIDE.search(text)):
        problems.append(f"the SQL calls {match.group(0)}, which changes the server or waits")
    for match in META.finditer(text):
        name, arg = match.group(1).lower(), match.group(2)
        if name in META_BAD or (name in ("g", "gx") and arg):
            problems.append(f"the psql command \\{match.group(1)} writes, runs or waits")
    return problems


def check_psql(args, env):
    """(problems, True when psql reads its SQL from stdin)."""
    problems, sql, i = [], [], 0
    if not any(READ_ONLY.search(e) for e in env):
        problems.append("psql without the read-only mode (PGOPTIONS with -c default_transaction_read_only=on)")
    while i < len(args):
        arg = args[i]
        if arg in ("-c", "--command"):
            sql.append(args[i + 1] if i + 1 < len(args) else "")
            i += 1
        elif arg.startswith("--command="):
            sql.append(arg.split("=", 1)[1])
        elif arg.startswith("-c") and len(arg) > 2:
            sql.append(arg[2:])
        elif re.match(r"-[foL]|--(?:file|output|log-file)(?:=|$)", arg):
            problems.append(f"psql {arg.split('=')[0][:12]} uses a file on the box")
        i += 1
    for text in sql:
        problems += sql_problems(text)
    return problems, not sql


def check_logs(args, label):
    problems = []
    if any(a in ("-f", "--follow") or "f" in short_flags(a) for a in args):
        problems.append(f"{label} -f follows the log and never ends")
    if not any(a.split("=")[0] in ("--tail", "-n", "--since") or re.fullmatch(r"-n\d+", a) for a in args):
        problems.append(f"{label} needs --tail or --since")
    return problems


def check_format(args, label):
    fmt = None
    for i, arg in enumerate(args):
        if arg in ("-f", "--format"):
            fmt = args[i + 1] if i + 1 < len(args) else ""
        elif arg.startswith("--format="):
            fmt = arg.split("=", 1)[1]
        elif arg.startswith("-f") and not arg.startswith("--"):
            fmt = arg[2:]
    if fmt is None:
        return [f"{label} needs --format: the full output holds the environment"]
    if re.search(r"env|\{\{\s*(?:json\s+)?\.\s*\}\}|\.Config\s*\}\}", fmt, re.I):
        return [f"{label}: the format prints the environment"]
    return []


def skip_options(args, with_value):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in with_value else 1
    return args[i:]


def check_exec(args):
    problems, env, i = [], [], 0
    while i < len(args) and args[i].startswith("-"):
        arg = args[i]
        name, eq, attached = arg.partition("=")
        i += 1
        if name in EXEC_VALUE:
            value = attached if eq else (args[i] if i < len(args) else "")
            i += 0 if eq else 1
            if name in ("-e", "--env"):
                env.append(value)
            elif name == "--env-file":
                problems.append("docker exec --env-file")
        elif name in ("-t", "--tty") or "t" in short_flags(arg):
            problems.append("docker exec -t needs a terminal")
        elif name in ("-d", "--detach", "--privileged") or "d" in short_flags(arg):
            problems.append(f"docker exec {arg}")
    if i + 1 >= len(args):
        return problems + ["docker exec with no container or no command"], False
    found, reads = check_command(args[i + 1:], env)
    return problems + found, reads


def check_docker(args):
    args = skip_options(args, DOCKER_VALUE)
    if not args:
        return ["docker with no command"], False
    group, rest = None, args
    if args[0] in DOCKER_GROUPS:
        group = args[0]
        rest = skip_options(args[1:], COMPOSE_VALUE) if group == "compose" else args[1:]
        if not rest:
            return [f"docker {group} with no command"], False
        if rest[0] not in DOCKER_GROUPS[group]:
            return [f"docker {group} {rest[0]} is not a read"], False
    elif args[0] not in DOCKER_READ:
        return [f"docker {args[0]} is not a read"], False
    action, rest = rest[0], rest[1:]
    label = f"docker {group + ' ' if group else ''}{action}"
    if action == "logs":
        return check_logs(rest, label), False
    if action == "stats":
        return ([] if "--no-stream" in rest else [f"{label} needs --no-stream"]), False
    if action == "inspect":
        return check_format(rest, label), False
    if action == "exec":
        return check_exec(rest)
    return [], False


def check_curl(args):
    problems, i = [], 0
    while i < len(args):
        arg = args[i]
        name = arg.split("=")[0]
        if name in ("-X", "--request") or (arg.startswith("-X") and len(arg) > 2):
            method = arg[2:] if arg.startswith("-X") and len(arg) > 2 else \
                (arg.split("=", 1)[1] if "=" in arg else (args[i + 1] if i + 1 < len(args) else ""))
            if method.upper() not in ("GET", "HEAD"):
                problems.append(f"curl {method or '-X'} is not a read")
        elif name.startswith("--data") or name in ("--form", "--upload-file", "--output", "--remote-name", "--config",
                                                   "--json") or short_flags(arg) & set("dFTOoK"):
            problems.append(f"curl {arg} sends or writes data")
        i += 1
    return problems


def check_command(words, env=()):
    """(problems, True when the command is psql that reads its SQL from stdin)."""
    words, more_env, _ = strip_prefix(words)
    if not words:
        return ["a command with no program"], False
    name, args = basename(words[0]), words[1:]
    env = [*env, *more_env]
    if name == "psql":
        return check_psql(args, env)
    if name == "docker":
        return check_docker(args)
    problems = [f"{name} {a} reads a secrets file" for a in args if secret_file(a)]
    if name in SIMPLE:
        pass
    elif name == "tail":
        if any(a in ("--follow", "--retry") or short_flags(a) & {"f", "F"} for a in args):
            problems.append("tail -f never ends")
    elif name == "sort":
        if any(a.startswith("--output") or "o" in short_flags(a) for a in args):
            problems.append("sort -o writes a file")
    elif name == "uniq":
        if len([a for a in args if not a.startswith("-")]) > 1:
            problems.append("uniq with two files writes the second one")
    elif name == "find":
        problems += [f"find {a} changes or runs" for a in args if a in FIND_BAD]
    elif name == "journalctl":
        if any(a.startswith(JOURNAL_BAD) or "f" in short_flags(a) for a in args):
            problems.append("journalctl: follow or a journal change")
        if not any(a.split("=")[0] in ("-n", "--lines", "--since", "-S") or re.fullmatch(r"-n\d+", a) for a in args):
            problems.append("journalctl needs -n or --since")
    elif name == "systemctl":
        action = next((a for a in args if not a.startswith("-")), "")
        if action not in SYSTEMCTL_READ:
            problems.append(f"systemctl {action} is not a read")
    elif name == "ip":
        place = [a for a in args if not a.startswith("-")]
        if not place or place[0] not in IP_OBJECTS or (len(place) > 1 and place[1] not in ("show", "list", "ls",
                                                                                          "get")):
            problems.append(f"ip {' '.join(place[:2])} is not a read")
    elif name == "curl":
        problems += check_curl(args)
    else:
        problems.append(f"{name} is not on the read list")
    return problems, False


def remote_problems(words, local, need_timeout, limit):
    """The problems of the remote command words; local is the simple command that holds the SSH call."""
    text = " ".join(words)
    if not text.strip():
        return ["no remote command (an interactive shell)"]
    problems = []
    if "$(" in text or "`" in text:
        problems.append("a command substitution ($( ) or backticks)")
    toks = tokens(text)
    if toks is None:
        return problems + ["the remote command has an open quote"]
    sql_stdin = False
    for part in commands(toks):
        if part["bg"]:
            problems.append("& runs a command in the background")
        for op, target in part["out"]:
            if target != "/dev/null" and not (op.startswith(">&") and target.isdigit()):
                problems.append(f"{op} {target} writes a file")
        problems += [f"< {target} reads a secrets file" for _, target in part["in"] if secret_file(target)]
        if not part["words"]:
            continue
        program, _, seconds = strip_prefix(part["words"])
        label = basename(program[0]) if program else "the command"
        if seconds is None and need_timeout and not part["piped"]:
            problems.append(f"{label} has no timeout: start it with timeout -k 5 20")
        if seconds is not None and seconds > limit:
            problems.append(f"timeout {seconds:g} s is over the {limit} s limit")
        found, reads = check_command(part["words"])
        problems += found
        if reads and part["piped"]:
            problems.append("psql reads its SQL from a pipe on the box: use -c or a heredoc")
        sql_stdin = sql_stdin or (reads and not part["piped"])
    if sql_stdin:
        if local["stdin"] is not None:
            problems += sql_problems(local["stdin"])
        elif local["piped"] or local["in"]:
            problems.append("psql reads its SQL from a local pipe or file: send it in a heredoc")
    return problems


def parse_ssh(args):
    """(destination, remote words, problems, option values)."""
    problems, values, i = [], [], 0
    while i < len(args) and args[i].startswith("-"):
        word = args[i]
        i += 1
        if word == "--":
            break
        letters = word[1:]
        for j, letter in enumerate(letters):
            if letter in SSH_BAD_FLAGS:
                problems.append(SSH_BAD_FLAGS[letter])
            if letter in SSH_VALUE:
                value = letters[j + 1:] or (args[i] if i < len(args) else "")
                i += 0 if letters[j + 1:] else 1
                values.append(value)
                if letter == "o" and SSH_BAD_OPTION.match(value + " "):
                    problems.append(f"-o {re.split(r'[= ]', value)[0]}")
                break
    destination = args[i] if i < len(args) else ""
    return destination, args[i + 1:], problems, values


def host_of(destination):
    host = destination.split("://", 1)[-1].rsplit("@", 1)[-1]
    if host.startswith("["):
        return host[1:].split("]")[0].lower()
    return (host.split(":")[0] if host.count(":") == 1 else host).lower()


def ssh_hostname(destination):
    """The HostName that ssh would use for destination (ssh -G reads the config only), or ''."""
    try:
        out = subprocess.run(["ssh", "-G", destination], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return ""
    match = re.search(r"^hostname\s+(\S+)", out.stdout, re.M)
    return match.group(1).lower() if match else ""


def creds_ssh_args(words):
    """The index of the first argument after `creds.py ssh` or `scrat [--home H] creds ssh`, or None."""
    for i, word in enumerate(words):
        if basename(word) == "creds.py" and words[i + 1:i + 2] == ["ssh"]:
            return i + 2
        if basename(word).lower() in ("scrat", "scrat.exe"):
            j = i + 3 if words[i + 1:i + 2] == ["--home"] else i + 1
            if words[j:j + 2] == ["creds", "ssh"]:
                return j + 2
    return None


def review(command, cfg, resolve=ssh_hostname):
    """None when the command makes no SSH call to a guarded host; else (its problems, [] for a short read; the
    scrat creds ssh names that it uses)."""
    settings = cfg.get("ssh_guard", {})
    hosts = [h.lower() for h in settings.get("hosts", HOSTS)]
    names = settings.get("creds", CREDS)
    limit = settings.get("max_seconds", MAX_SECONDS)
    mentions = any(h in command.lower() for h in hosts) or any(n in command for n in names)

    def guarded(host):
        if not host or host in hosts:
            return bool(host)
        return not re.fullmatch(r"[\d.]+|[0-9a-f]*:[0-9a-f:]*", host) and resolve(host) in hosts

    text, bodies = split_heredocs(command)
    toks = tokens(text)
    if toks is None:
        return ["the guard cannot read the command (an open quote)"] if mentions else None
    found, problems, used = False, [], []
    for local in commands(toks, bodies):
        words = local["words"]
        at = creds_ssh_args(words)
        if at is not None:
            args = words[at:]
            if not args or args[0] not in names:
                continue
            found = True
            used.append(args[0])
            head, remote = (args[1:args.index("--")], args[args.index("--") + 1:]) if "--" in args else (args[1:], [])
            for i, arg in enumerate(head):
                value = arg.split("=", 1)[1] if arg.startswith("--timeout=") else \
                    (head[i + 1] if arg == "--timeout" and i + 1 < len(head) else None)
                seconds = duration(value) if value is not None else None
                if value is not None and (seconds is None or seconds > limit):
                    problems.append(f"--timeout {value} is over the {limit} s limit")
            problems += remote_problems(remote, local, False, limit)
            continue
        index = command_word(words)
        if index is None:
            continue
        program, args = basename(words[index]), words[index + 1:]
        if program in COPY:
            places = [a for a in args if not a.startswith("-")]
            if any(guarded(host_of(a.split(":")[0])) for a in places if ":" in a) or \
                    (program == "sftp" and places and guarded(host_of(places[0]))):
                found = True
                problems.append(f"{program} copies files to or from the prod box")
        elif program == "ssh":
            destination, remote, flags, values = parse_ssh(args)
            via = any(h in v.lower() for v in values for h in hosts)
            if guarded(host_of(destination)):
                found = True
                problems += flags + remote_problems(remote, local, True, limit)
            elif via:
                found = True
                problems.append("the prod box as a jump host or a proxy")
    if not found:
        return (["the guard cannot read the SSH call to the prod box"], []) if mentions and SSH_WORD.search(command) \
            else None
    return list(dict.fromkeys(problems)), list(dict.fromkeys(used))


def ask(reason):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                   "permissionDecisionReason": reason}}


def decide(data, cfg, prior=None, resolve=ssh_hostname):
    """Add the SSH review to prior (a decision of the credential guard, or None). Returns a hook output or None.
    A short read with plain ssh goes on to the normal permission rules; scrat creds ssh always asks."""
    if data.get("tool_name") not in SHELL_TOOLS:
        return prior
    found = review(str((data.get("tool_input") or {}).get("command", "")), cfg, resolve)
    if found is None:
        return prior
    problems, used = found
    if not problems and not used:
        return prior
    parts = [(prior or {}).get("hookSpecificOutput", {}).get("permissionDecisionReason", "")]
    if used:
        parts.append(f"Credential use: {', '.join(used)} (scrat creds ssh). Approve this one run.")
    if problems:
        shown = "; ".join(problems[:5]) + (f"; and {len(problems) - 5} more" if len(problems) > 5 else "")
        parts.append(f"SSH to the prod box, NOT a short read: {shown}. Read-only by default: "
                     "approve only a change that you asked for.")
    else:
        parts.append("SSH to the prod box: a short read.")
    return ask(" ".join(p for p in parts if p))
