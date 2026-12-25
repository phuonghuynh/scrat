"""Set single rows of scrat.toml or scrat.local.toml, and keep each other line and comment. Standard library only.

The new text is parsed again: when it does not hold exactly the old config plus the new rows, nothing is written.
"""
import copy
import json
import os
from pathlib import Path
import re
import tomllib

BARE = re.compile(r"[A-Za-z0-9_-]+")


def toml(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{toml_key(k)} = {toml(v)}" for k, v in value.items()) + " }"
    return json.dumps(str(value), ensure_ascii=False)


def toml_key(key, quote=False):
    return key if BARE.fullmatch(key) and not quote else json.dumps(key, ensure_ascii=False)


def header(table):
    """The table name of a "[a.b]" line as a tuple, or None."""
    line = table.strip()
    if not line.startswith("[") or line.startswith("[["):
        return None
    try:
        found, path = tomllib.loads(line), []
    except tomllib.TOMLDecodeError:
        return None
    while isinstance(found, dict) and found:
        key = next(iter(found))
        path.append(key)
        found = found[key]
    return tuple(path)


def key_of(line):
    try:
        found = tomllib.loads(line)
    except tomllib.TOMLDecodeError:
        return None
    return next(iter(found), None)


def set_row(text, table, key, value):
    """The text with one row of a table (a tuple of names) set. A new row goes to the end of its table; a table that
    is not there goes to the end of the file."""
    lines = text.splitlines()
    head = next((n for n, line in enumerate(lines) if header(line) == table), None)
    quote = any(c in key for c in "/.") or table[0] in ("docs", "remotes", "repos", "accounts")
    row = f"{toml_key(key, quote)} = {toml(value)}"
    if head is None:
        name = ".".join(toml_key(part) for part in table)
        return text.rstrip("\n") + ("\n\n" if text.strip() else "") + f"[{name}]\n{row}\n"
    end = next((n for n in range(head + 1, len(lines)) if header(lines[n]) is not None
                or lines[n].startswith("[[")), len(lines))
    at = next((n for n in range(head + 1, end) if key_of(lines[n]) == key), None)
    if at is not None:
        lines[at] = row
    else:
        while end > head + 1 and (not lines[end - 1].strip() or lines[end - 1].startswith("#")):
            end -= 1                                                # blank and comment lines belong to the next table
        lines.insert(end, row)
    return "\n".join(lines) + "\n"


def edited(text, rows):
    """The text with the rows [(table tuple, key, value)] set, or SystemExit when another part would change."""
    want = copy.deepcopy(tomllib.loads(text))
    for table, key, value in rows:
        text = set_row(text, table, key, value)
        place = want
        for name in table:
            place = place.setdefault(name, {})
        place[key] = value
    try:
        good = tomllib.loads(text) == want
    except tomllib.TOMLDecodeError:
        good = False
    if not good:
        raise SystemExit("The config has a form that scrat cannot edit. Nothing was written. Set by hand: "
                         + "; ".join(f"[{'.'.join(t)}] {toml_key(k, True)} = {toml(v)}" for t, k, v in rows))
    return text


def write(path, rows):
    path = Path(path)
    text = edited(path.read_text(encoding="utf-8") if path.is_file() else "", rows)
    tmp = path.with_name(path.name + ".scrat.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
