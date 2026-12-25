"""`scrat org list | add | skip | scan`: the orgs of the developer. Each change is a preview without --apply.

- list: each GitHub owner that has a checkout under work_root, and the answer of the developer: an org, "do not care"
  (skip), or no answer yet. It reads files and local git only.
- add NAME: the owner of the code, the folder under work_root and the docs home of an org. `--docs repo` (default)
  keeps the docs in the org's own repos, and ~/.scrat holds refs only: no notes (`notes = false`) and the tasks in
  tasks.local/ (git-ignored). `--docs OWNER` keeps them in private repos OWNER/REPO-docs, with notes and tasks in git.
- skip: "do not care". No tasks, no daily ask, no finish check, no docs home and no scan for an owner or a folder.
- scan NAME: org_scan.py.
"""
import argparse
from collections import Counter
import re
import sys

from . import config_edit
from . import docs_home
from . import org_scan
from . import repo_map

NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
HOST = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+")
GITHUB = "github.com"
NO_ANSWER = "no answer"


def checkouts(cfg):
    """[(path under work_root, remote key or None)] of the git repos one or two levels below work_root."""
    work, out = docs_home.work_root(cfg), []
    def children(folder):
        try:
            return sorted(p for p in folder.iterdir() if p.is_dir() and not p.name.startswith("."))
        except OSError:
            return []
    for first in children(work):
        for folder in [first] if (first / ".git").exists() else children(first):
            if (folder / ".git").exists():
                out.append((folder.relative_to(work).as_posix(), repo_map.remote_key(folder)))
    return out


def answer(cfg, rel, key):
    """The org key, "skip" or NO_ANSWER, by the rules of repo_map.find_project."""
    parts = (key or "").split("/")
    remotes = cfg.get("remotes", {})
    by_remote = remotes.get("/".join(parts[:2]), remotes.get(parts[0]))
    if rel in cfg.get("repos", {}):
        return cfg["repos"][rel]
    if by_remote == "skip":
        return "skip"
    if "/" in rel and rel.split("/")[0] in cfg.get("groups", {}):
        return cfg["groups"][rel.split("/")[0]]
    return by_remote or NO_ANSWER


def list_lines(cfg):
    counts = Counter()
    for rel, key in checkouts(cfg):
        owner = "/".join(key.split("/")[:2]) if key else "(no remote)"
        counts[(owner, rel.split("/")[0] if "/" in rel else ".", answer(cfg, rel, key))] += 1
    lines = ["| Owner | Folder | Repos | Answer |", "| --- | --- | --- | --- |"]
    order = sorted(counts.items(), key=lambda row: (row[0][2] != NO_ANSWER, -row[1], row[0]))
    lines += [f"| {owner} | {folder} | {n} | {'do not care' if org == 'skip' else org} |"
              for (owner, folder, org), n in order]
    open_owners = sorted({owner for (owner, _, org) in counts if org == NO_ANSWER and owner != "(no remote)"})
    if open_owners:
        lines += ["", f"No answer yet: {len(open_owners)} owner(s). For each one: scrat org add NAME --owner OWNER "
                      "--folder FOLDER, or do not care: scrat org skip --owner OWNER. A host that is not github.com "
                      "needs --host HOST; with no --owner, the answer is for the whole host. Folder . is work_root: "
                      "leave --folder out."]
    return lines


def owner_key(owner, host):
    """The [remotes] key: "host/owner", or the host for each owner of an own server (GitHub Enterprise)."""
    host = host.lower()
    if not HOST.fullmatch(host):
        raise SystemExit(f"'{host}' is not a host name, such as github.com")
    if not owner:
        if host == GITHUB:
            raise SystemExit("Give --owner: github.com has many owners")
        return host
    owner = owner.lower()
    if not docs_home.OWNER.fullmatch(owner):
        raise SystemExit(f"'{owner}' is not a GitHub owner: give the name only, such as my-company")
    return f"{host}/{owner}"


def folder_name(folder):
    folder = folder.strip("/")
    if not folder or "/" in folder or folder.startswith("."):
        raise SystemExit("--folder is one folder directly under work_root, such as my-company")
    return folder


def free(cfg, table, key, org):
    """Refuse to take an owner or a folder away from another org."""
    now = cfg.get(table, {}).get(key)
    if now not in (None, "skip", org):
        raise SystemExit(f"[{table}] {key} is the org {now}. Change that row by hand if you want this.")


def add_rows(cfg, name, owner, folder=None, docs="repo", login=None, host=GITHUB):
    """(the rows of scrat.toml, the rows of scrat.local.toml) for a new or changed org."""
    if not NAME.fullmatch(name) or name == "skip":
        raise SystemExit("The org name has lower-case letters, digits, - and _, such as my-company")
    if docs != "repo" and not docs_home.OWNER.fullmatch(docs):
        raise SystemExit("--docs is repo (the org's own repos) or a GitHub owner")
    key = owner_key(owner, host)
    free(cfg, "remotes", key, name)
    if folder:
        folder = folder_name(folder)
        free(cfg, "groups", folder, name)
    old, table = cfg.get("orgs", {}).get(name) or {}, ("orgs", name)
    shared = []
    if "calendar" not in old:
        shared.append((table, "calendar", f"tasks.local/{name}" if docs == "repo" else f"knowledge/tasks/{name}"))
    if docs == "repo" and "notes" not in old:
        shared.append((table, "notes", False))
    shared += [(table, "docs", docs), (("remotes",), key, name)]
    if login:
        if docs == "repo":
            raise SystemExit("--login is the gh login of the docs owner: give --docs OWNER too")
        shared.append((("accounts",), docs, login))
    return shared, [(("groups",), folder, name)] if folder else []


def skip_rows(cfg, owner=None, folder=None, host=GITHUB):
    if not owner and not folder and host == GITHUB:
        raise SystemExit("Give --owner OWNER, --folder FOLDER, or both; or --host HOST for a whole server")
    shared, local = [], []
    if owner or host != GITHUB:
        key = owner_key(owner, host)
        free(cfg, "remotes", key, "skip")
        shared.append((("remotes",), key, "skip"))
    if folder:
        folder = folder_name(folder)
        free(cfg, "groups", folder, "skip")
        local.append((("groups",), folder, "skip"))
    return shared, local


def change(shared, local, apply):
    """Show the rows of both files, and with apply write them. Both edits are checked before the first write."""
    lines = []
    todo = [(path, rows) for path, rows in ((repo_map.MAP, shared), (repo_map.LOCAL_MAP, local)) if rows]
    for path, rows in todo:
        config_edit.edited(path.read_text(encoding="utf-8") if path.is_file() else "", rows)
        lines += [f"{'Wrote' if apply else 'Preview'}: {path.name} [{'.'.join(t)}] {k} = {config_edit.toml(v)}"
                  for t, k, v in rows]
    if apply:
        for path, rows in todo:
            config_edit.write(path, rows)
    else:
        lines.append("Nothing was written. Give --apply to write it.")
    return lines


def add_notes(cfg, name, docs, apply):
    lines = []
    if docs == "repo":
        lines.append(f"The docs of {name} stay in its own repos. ~/.scrat holds refs only, no notes of {name}.")
        ignored = repo_map.subprocess.run(["git", "-C", str(repo_map.ROOT), "check-ignore", "-q", f"tasks.local/{name}/x"],
                                          capture_output=True).returncode == 0
        if not ignored and "calendar" not in (cfg.get("orgs", {}).get(name) or {}):
            lines.append("Add tasks.local/ to the .gitignore of the home: its tasks must not go to git.")
    else:
        lines.append(f"The docs of {name} go to private repos of {docs}: {docs}/REPO-docs. Check that the org permits it.")
    return lines + ([f"Next: scrat org scan {name}"] if apply else [])


def ask(args, say=input):
    """The missing answers of `add`, in a terminal. With no terminal (an agent), the flags give them."""
    if args.owner or args.host != GITHUB:
        args.docs = args.docs or "repo"
        return args
    if not sys.stdin.isatty():
        raise SystemExit("Give --owner OWNER, or --host HOST: there is no terminal for the question")
    args.owner = say(f"GitHub owner of the code of {args.name}: ").strip()
    args.folder = args.folder or say("Folder of its repos, directly under work_root [none]: ").strip() or None
    args.docs = args.docs or say("Docs home: repo (the org's own repos) or a GitHub owner [repo]: ").strip() or "repo"
    return args


def parser():
    top = argparse.ArgumentParser(prog="scrat org", description=__doc__.split("\n\n")[0])
    sub = top.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="the GitHub owners on this device and your answer for each one (read only)")
    add = sub.add_parser("add", help="add or change an org (a preview without --apply)")
    add.add_argument("name", help="a short name, such as my-company")
    add.add_argument("--owner", help="the GitHub owner of its code (not needed with --host: the whole server)")
    add.add_argument("--folder", help="the folder of its repos, directly under work_root (leave it out when there is none)")
    add.add_argument("--docs", help="repo: the docs stay in the org's repos (default); or a GitHub owner that holds "
                                    "private REPO-docs repos")
    add.add_argument("--login", help="the gh login of the docs owner, when it is not the active login")
    skip = sub.add_parser("skip", help="do not care about an owner or a folder (a preview without --apply)")
    skip.add_argument("--owner")
    skip.add_argument("--folder")
    for command in (add, skip):
        command.add_argument("--host", default=GITHUB, help="the git host, such as a GitHub Enterprise server (default: github.com)")
        command.add_argument("--apply", action="store_true")
    scan = sub.add_parser("scan", help="what the repos of an org miss: docs, rules, the map (read only without --apply)")
    scan.add_argument("name")
    scan.add_argument("--remote", action="store_true", help="also ask GitHub: repos not on this device, archived repos, "
                                                            "docs repos that exist")
    scan.add_argument("--apply", nargs="+", metavar="ID", default=[], help="do the picked suggestions, such as app:docs")
    return top


def main(argv):
    args = parser().parse_args(argv)
    cfg, _ = repo_map.load_maps()
    if args.action == "list":
        lines = list_lines(cfg)
    elif args.action == "scan":
        lines = org_scan.run(cfg, args.name, args.remote, args.apply)
    elif args.action == "skip":
        lines = change(*skip_rows(cfg, args.owner, args.folder, args.host), args.apply)
    else:
        args = ask(args)
        rows = add_rows(cfg, args.name, args.owner, args.folder, args.docs, args.login, args.host)
        lines = change(*rows, args.apply) + add_notes(cfg, args.name, args.docs, args.apply)
    print("\n".join(lines))
    return 0
