"""The shape of a shell command: the program, the known sub-command and the flags, with no value. Standard library only.

A log row of the failure rules (failures.py) holds a shape, never the command text. `sed -i 's/a/b/' notes.md` becomes
`sed -i <str> <path>`. Only words from a fixed list, programs that this device has and plain flag names stay; each
other word becomes a placeholder, so a name, a path or a secret cannot stay in a shape.
"""
from dataclasses import dataclass
import re
import shutil

HEREDOC = re.compile(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_]\w*)\1")
ASSIGN = re.compile(r"[A-Za-z_]\w*=")
FLAG_VALUE = re.compile(r"(--?[A-Za-z][A-Za-z-]*)=(.*)", re.S)
LONG_FLAG = re.compile(r"--[a-z][a-z-]{0,30}")
SHORT_FLAG = re.compile(r"-[A-Za-z]{1,3}")
KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "(", "time"}
NO_COMMAND = {"for", "done", "fi", "case", "esac", "}", ")", "function", "select"}
# Programs that a device may miss: their names stay in a shape although the device does not have them.
KNOWN = {"awk", "base64", "brew", "cat", "cp", "curl", "date", "docker", "egrep", "find", "gawk", "gdate", "gh", "ggrep",
         "git", "grep", "gsed", "gtimeout", "head", "java", "jq", "ls", "make", "md5", "md5sum", "mv", "node", "npm",
         "npx", "pip", "pip3", "pnpm", "psql", "pytest", "python", "python3", "readlink", "realpath", "rg", "rm", "sed",
         "seq", "sha256sum", "shasum", "shuf", "sort", "stat", "tac", "tail", "tar", "timeout", "tree", "uv", "watch",
         "wget", "xargs", "yarn", "yq",
         "cd", "echo", "eval", "exit", "export", "printf", "read", "set", "source", "test", "[", "[[", "true", "type"}
SUBCOMMANDS = {
    "git": "add am apply bisect blame branch checkout cherry-pick clean clone commit config diff fetch init log ls-files "
           "ls-tree merge mv pull push rebase remote reset restore rev-list rev-parse rm show stash status switch tag "
           "worktree list remove prune",
    "gh": "api auth issue pr release repo run workflow label project secret search variable cache view list create edit "
          "close comment merge checks diff clone status watch delete rename",
    "docker": "build compose exec images inspect logs network ps pull push rm rmi run start stop volume up down ls",
    "uv": "add build lock pip python remove run sync tool venv install uninstall upgrade list",
    "npm": "ci exec install run test start build publish outdated audit ls",
    "pnpm": "add install exec dlx run test start build remove list update",
    "yarn": "add install run test start build remove",
    "brew": "install uninstall list info search services upgrade update",
    "scrat": "bench check-links creds doctor eval freshness hook install judge leak-scan memory notes publish quality "
             "recall-report register rules sync tasks trace add daily done list log move pull reviews todos run",
}
SUBCOMMANDS = {program: set(words.split()) for program, words in SUBCOMMANDS.items()}


@dataclass
class Segment:
    """One simple command of a command line."""
    text: str           # its text, for a rule match only: it never goes into a log
    words: list


def drop_heredocs(command):
    """The command without the text of its heredocs."""
    out, ends = [], []
    for line in command.split("\n"):
        if ends:
            if line.strip() == ends[0]:
                ends.pop(0)
            continue
        out.append(line)
        ends = [m.group(2) for m in HEREDOC.finditer(line)]
    return "\n".join(out)


def pieces(command, escape="\\"):
    """The simple commands as raw word lists: split at ; & | and new lines, outside quotes and $( )."""
    found, words, word, quote, depth, i = [], [], "", "", 0, 0

    def end_word():
        nonlocal word
        if word:
            words.append(word)
        word = ""

    def end_command():
        nonlocal words
        end_word()
        if words:
            found.append(words)
        words = []

    while i < len(command):
        char, after = command[i], command[i + 1:i + 2]
        if char == escape and quote != "'":
            if after != "\n":
                word += char + after
            i += 2
            continue
        if quote:
            quote = "" if char == quote else quote
            word += char
        elif char in "'\"`":
            quote = char
            word += char
        elif depth or (char in "$<>" and after == "("):
            depth += (char == "(") - (char == ")")
            word += char
            if not depth and after == "(":
                depth, word, i = 1, word + after, i + 1
        elif char == "#" and not word:
            while i < len(command) and command[i] != "\n":
                i += 1
            continue
        elif char in ";|\n" or (char == "&" and after != ">" and not word.endswith((">", "<"))):
            end_command()
        elif char.isspace():
            end_word()
        else:
            word += char
        i += 1
    end_command()
    return found


def segments(command, tool="Bash"):
    """The simple commands with their leading keywords, VAR=value words and redirections left out."""
    out = []
    for words in pieces(drop_heredocs(command), "`" if tool == "PowerShell" else "\\"):
        while words and (words[0] in KEYWORDS or ASSIGN.match(words[0])):
            words = words[1:]
        if words:
            words = [words[0].lstrip("(") or words[0], *words[1:]]
        kept, skip = [], False
        for word in words:
            if skip:
                skip = False
            elif re.match(r"(?:\d*|&)[<>]", word) and not word.startswith(("<(", ">(")):
                skip = bool(re.fullmatch(r"(?:\d*|&)[<>]{1,3}[|-]?", word))
            else:
                kept.append(word)
        if kept and kept[0] not in NO_COMMAND:
            out.append(Segment(" ".join(kept), kept))
    return out


def program(segment, which=shutil.which):
    """The name of the program when it is a known one, else `<path>` or `<program>`."""
    word = segment.words[0].strip("\"'")
    name = re.split(r"[\\/]", word)[-1]
    name = name[:-4] if name.lower().endswith(".exe") else name
    if name in KNOWN or (re.fullmatch(r"[A-Za-z][\w.+-]{0,23}", name) and which(name)):
        return name
    return "<path>" if name != word else "<program>"


def value(word):
    """The placeholder of a word that is not a flag."""
    if word in ("''", '""'):
        return "<empty>"
    if word[:1] in "'\"" or "'" in word or '"' in word:
        return "<str>"
    if "$" in word or "`" in word:
        return "<var>"
    if re.match(r"[a-z][a-z0-9+.-]*://", word, re.I):
        return "<url>"
    if re.fullmatch(r"[+-]?\d+(?:[.:,-]\d+)*", word):
        return "<n>"
    if re.search(r"[*?\[]", word):
        return "<glob>"
    if re.search(r"[\\/~]|^\.|\.\w{1,6}$", word):
        return "<path>"
    return "<arg>"


def flag(word):
    """A flag with no value in it, or None when the word is not a flag."""
    if word in ("-", "--"):
        return word
    if not re.match(r"--?[A-Za-z]", word):
        return "-<n>" if re.fullmatch(r"-\d+", word) else None
    match = FLAG_VALUE.fullmatch(word)
    if match:
        return f"{flag(match.group(1))}={value(match.group(2)) if match.group(2) else ''}"
    return word if LONG_FLAG.fullmatch(word) or SHORT_FLAG.fullmatch(word) else "-<x>"


def shape(segment, which=shutil.which):
    """The shape of one simple command. The same placeholder again and again becomes one, with a +."""
    name = program(segment, which)
    out, known = [name], SUBCOMMANDS.get(name, set())
    for word in segment.words[1:]:
        item = flag(word)
        if item is None and word in known:
            item = word
        else:
            known = known if item is not None else set()       # a value ends the sub-commands
            item = item if item is not None else value(word)
        if item.startswith("<") and out[-1].rstrip("+") == item:
            out[-1] = item + "+"
        else:
            out.append(item)
    return " ".join(out)
