"""`scrat creds add`: a person adds one credential in a terminal. Standard library only.

It asks for the service, the URL, the user, a hidden password and more hidden keys. It appends a `# heading` and
`KEY=value` lines to the plain-text source of the creds checkout and a row to the catalog note. It prints key names
and value lengths only. At the end it can commit and push the source: the push starts the encrypt workflow of the
creds repo, which writes the encrypted file into the home.
Agents never run it: the PreToolUse guard refuses it, and it needs a terminal for the hidden input.
"""
import getpass
from pathlib import Path
import re
import subprocess
import sys

KEY_NAME = re.compile(r"[A-Z][A-Z0-9_]*")
CATALOG_NOTE = """---
title: Credentials catalog
type: note
permalink: secrets/catalog
tags: [secrets, catalog]
---

# Credentials catalog

References to the credentials that agents can use. This note holds no values: `scrat creds` reads the table below.
Agents run `scrat creds run NAME -- COMMAND`; a person adds a credential with `scrat creds add` in a terminal.

| Name | File | Keys | Tier | Purpose | Used by | Rotate by |
| --- | --- | --- | --- | --- | --- | --- |
"""
KEY_LINE = re.compile(r"^([A-Z][A-Z0-9_]*)=")


def key_prefix(heading):
    return re.sub(r"[^A-Z0-9]+", "_", heading.upper()).strip("_")


def source_keys(path):
    """Key names of the plain-text source. Reads names only."""
    if not path.is_file():
        return []
    return [m.group(1) for line in path.read_text(encoding="utf-8").splitlines() if (m := KEY_LINE.match(line))]


def check_entry(path, heading, pairs):
    """Problems of a new entry; an empty list when it can be written."""
    problems = []
    if not heading.strip() or any(c in heading for c in "\r\n"):
        problems.append("the service name is empty or has a line break")
    existing, seen = set(source_keys(path)), set()
    for key, value in pairs:
        if not KEY_NAME.fullmatch(key):
            problems.append(f"{key}: a key name has A-Z, 0-9 and _ only, and starts with a letter")
        if key in existing:
            problems.append(f"{key}: already in {path.name}; edit that line instead")
        if key in seen:
            problems.append(f"{key}: given twice")
        seen.add(key)
        if not value or any(c in value for c in "\r\n"):
            problems.append(f"{key}: the value is empty or has a line break")
        elif value != value.strip():
            problems.append(f"{key}: the value starts or ends with a space")
    return problems


def append_entry(path, heading, pairs):
    """Append '# heading' and the KEY=value lines, with one blank line before them."""
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    lead = "" if not text else ("\n" if text.endswith("\n") else "\n\n")
    block = lead + f"# {heading.strip()}\n" + "".join(f"{key}={value}\n" for key, value in pairs)
    with open(path, "a", encoding="utf-8", newline="\n") as out:
        out.write(block)


def catalog_row(name, file, keys, tier, purpose, used_by):
    clean = lambda text: (text or "—").replace("|", "/").strip()  # noqa: E731
    return (f"| `{name}` | `{file}` | {', '.join(f'`{k}`' for k in keys)} | {tier} | {clean(purpose)} | "
            f"{clean(used_by)} | — |")


def add_catalog_row(path, row):
    """Insert the row after the last row of the table whose header starts with '| Name |'. With no note, make it."""
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(CATALOG_NOTE, encoding="utf-8", newline="\n")
    lines = path.read_text(encoding="utf-8").splitlines()
    header = next((i for i, line in enumerate(lines) if re.match(r"^\|\s*Name\s*\|", line, re.I)), None)
    if header is None:
        raise ValueError(f"{path}: no table with a Name column")
    end = header
    while end + 1 < len(lines) and lines[end + 1].startswith("|"):
        end += 1
    lines.insert(end + 1, row)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def ask(prompt, default=""):
    answer = input(f"{prompt}{f' [{default}]' if default else ''}: ").strip()
    return answer or default


def hidden(prompt):
    return getpass.getpass(f"{prompt} (hidden): ")


def run(args, cwd=None):
    out = subprocess.run(args, cwd=cwd)
    if out.returncode != 0:
        sys.exit(f"Stopped: {' '.join(args[:3])} … exited with {out.returncode}")


def add(source, target, catalog, names, settings):
    """The terminal flow. names: the catalog names in use. settings: the [secrets] table."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.exit("scrat creds add asks questions and reads values without echo: a person runs it in a terminal")
    if not source.parent.is_dir():
        sys.exit(f"No checkout at {source.parent}. Clone {settings.get('repo', 'the creds repo')} first.")
    print(f"Add a credential to {source}. Values are not shown. Ctrl+C stops with no change.\n")
    heading = ask("Service, such as 'Grafana prod'")
    prefix = ask("Key prefix", key_prefix(heading))
    pairs = []
    for field, label in (("URL", "URL"), ("USER", "User name")):
        value = ask(f"{label} (empty: none)")
        if value:
            pairs.append((f"{prefix}_{field}", value))
    password = hidden("Password (empty: none)")
    if password:
        if hidden("Password again") != password:
            sys.exit("The two passwords differ. No change.")
        pairs.append((f"{prefix}_PASS", password))
    while (extra := key_prefix(ask("Another key, such as TOKEN or SSH_HOST (empty: done)"))):
        pairs.append((f"{prefix}_{extra}", hidden(f"Value of {prefix}_{extra}")))
    if not pairs:
        sys.exit("Nothing to add.")
    problems = check_entry(source, heading, pairs)
    if problems:
        sys.exit("No change:\n- " + "\n- ".join(problems))
    name = ask("Catalog name, such as work/grafana (a scope, then the service)", prefix.lower().replace("_", "-"))
    if name in names:
        sys.exit(f"No change: {name} is already in the catalog.")
    tier = ask("Tier: agent (agents can use it after approval) or owner", "agent")
    if tier not in ("agent", "owner"):
        sys.exit("No change: the tier is agent or owner.")
    purpose = ask("Purpose, one line")
    used_by = ask("Used by: repo names (empty: none)")
    print(f"\n# {heading}")
    for key, value in pairs:
        print(f"{key}=<{len(value)} characters>")
    if ask("\nWrite these lines and the catalog row? y/N").lower() != "y":
        sys.exit("No change.")
    append_entry(source, heading, pairs)
    add_catalog_row(catalog, catalog_row(name, target, [k for k, _ in pairs], tier, purpose, used_by))
    print(f"Written: {source.name} (+{len(pairs)} keys) and the catalog row {name}.")
    repo, workflow = settings.get("repo"), settings.get("workflow")
    print(f"\nNext: commit and push {source.name}; the push starts the workflow {workflow} of {repo}. When it ends, "
          "pull the home, run scrat creds check, and commit the catalog in the notes repo.")
    if repo and ask("Commit and push the source now? y/N").lower() == "y":
        run(["git", "-C", str(source.parent), "add", source.name])
        run(["git", "-C", str(source.parent), "commit", "-q", "-m", f"{source.name}: add {heading.strip()}"])
        run(["git", "-C", str(source.parent), "push", "-q"])
        print(f"Pushed. Watch the workflow: gh run list -R {repo} --workflow {workflow} --limit 1. Then pull the home "
              "and run scrat creds check.")
