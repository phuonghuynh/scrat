"""`scrat contracts [NAME] [--at FOLDER...]`: compare each contract file with the copies of its consumers. Read only.

A contract is the file that defines an API or a message that two repos share. The provider repo owns the file; each
consumer keeps a copy, and tests its code against that copy in its own CI, with no scrat there. In scrat.toml:

    [contracts.orders]
    provider = "github.com/OWNER/api"
    file = "contracts/orders.schema.json"
    [contracts.orders.consumers]
    "github.com/OWNER/agent" = "contracts/orders.schema.json"

It compares the files of the checkouts on this device, line ends not counted. --at names worktrees: each one takes the
place of the checkout with the same remote, so a change is checked before its merge. Exit code 1: a copy is old or a
file is missing. A repo with no checkout here is "not checked".
"""
import hashlib
from pathlib import Path

from . import freshness
from . import repo_map


def digest(file):
    try:
        return hashlib.sha256(file.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:12]
    except OSError:
        return None


def inside(top, rel):
    """The file in a checkout, or None for a path that leaves it."""
    file = (top / str(rel)).resolve()
    return file if file.is_relative_to(top.resolve()) else None


def table(cfg, name=None):
    """{name: contract}. SystemExit on a bad row or an unknown name."""
    found = cfg.get("contracts") or {}
    if name and name not in found:
        raise SystemExit(f"No contract {name} in scrat.toml. Contracts: {', '.join(found) or 'none'}")
    for key, row in found.items():
        if not isinstance(row, dict) or not isinstance(row.get("provider"), str) or not isinstance(row.get("file"), str) \
                or not isinstance(row.get("consumers"), dict) or not row["consumers"]:
            raise SystemExit(f"[contracts.{key}] needs provider, file and a table consumers")
    return {name: found[name]} if name else found


def places(folders):
    """{remote key: folder} of the worktrees of --at."""
    out = {}
    for folder in folders:
        key = repo_map.remote_key(folder) if Path(folder).is_dir() else None
        if not key:
            raise SystemExit(f"--at {folder}: not a git checkout with a remote")
        out[key] = Path(folder)
    return out


def check(cfg, name=None, at=()):
    """[(contract, repo key, file, state)]; the state is source, same, old, missing or not checked."""
    repos, given, out = freshness.Repos(cfg), places(at), []
    def look(key, rel):
        top = given.get(key.lower()) or repos.source(key)
        if top is None:
            return "not checked", None
        file = inside(top, rel)
        found = digest(file) if file else None
        return ("ok" if found else "missing"), found
    for contract, row in table(cfg, name).items():
        state, source = look(row["provider"], row["file"])
        out.append((contract, row["provider"], row["file"], "source" if source else state))
        for key, rel in row["consumers"].items():
            state, copy = look(key, rel)
            if copy:
                state = "not checked" if source is None else "same" if copy == source else "old"
            out.append((contract, key, rel, state))
    return out


def run(cfg, name=None, at=()):
    """(the report, the exit code)."""
    rows = check(cfg, name, at)
    if not rows:
        return "No [contracts.NAME] table in scrat.toml.", 0
    bad = [row for row in rows if row[3] in ("old", "missing")]
    lines = ["| Contract | Repo | File | State |", "| --- | --- | --- | --- |"]
    lines += [f"| {contract} | {key} | {rel} | {state} |" for contract, key, rel, state in rows]
    lines += ["", f"{len(bad)} to fix: copy the file of the source, then change the code of that repo." if bad else
              "Each checked copy is the same as its source."]
    return "\n".join(lines), 1 if bad else 0
