"""The `scrat` command. Each part of the kit adds its sub-command here as it arrives.

`--home PATH` names the notes repo for this run. It sets SCRAT_HOME before a part loads its config.
"""
import argparse
from datetime import date
import json
import os
from pathlib import Path
import sys

from . import __version__


def parser():
    top = argparse.ArgumentParser(prog="scrat", description="Memory and guard rails for coding agents, kept in git.")
    top.add_argument("--version", action="version", version=f"scrat {__version__}")
    top.add_argument("--home", type=Path, help="the notes repo (default: SCRAT_HOME, else the nearest folder "
                     "upward with scrat.toml, else ~/.scrat)")
    commands = top.add_subparsers(dest="command", metavar="COMMAND")

    init = commands.add_parser("init", help="make the scrat home of this device (default ~/.scrat) and its private "
                               "repo <gh login>/.scrat, or clone that repo when it exists")
    init.add_argument("folder", type=Path, nargs="?", help="a new or empty folder (default: ~/.scrat)")
    answer = init.add_mutually_exclusive_group()
    answer.add_argument("--yes", action="store_true", help="yes to the question: create or clone the repo .scrat")
    answer.add_argument("--no-repo", action="store_true", help="no repo: a local home only")

    memory = commands.add_parser("memory", help="the local search stack: Basic Memory in Docker, and its MCP server")
    memory.add_argument("action", choices=["up", "index", "test", "mcp"],
                        help="up: start, index, register; index: index the notes again; test: the smoke test; "
                             "mcp: the MCP server over stdio (clients start it)")
    memory.add_argument("--client", choices=["claude", "codex", "both", "none"], default="none",
                        help="up: register the MCP server in this client (default: none)")

    install = commands.add_parser("install", help="the hooks, agent files and recall rule on this device "
                                  "(a preview without --apply)")
    install.add_argument("--apply", action="store_true", help="write; without it, a preview only")
    install.add_argument("--replace", action="store_true", help="replace an agent file that differs (backup first)")
    install.add_argument("--remove", action="store_true", help="take the scrat hooks and the links out")
    install.add_argument("--import", dest="import_home", action="store_true",
                         help="copy the agent files of this device into agents/ of the notes repo once")

    register = commands.add_parser("register", help="write the index note of a source repo (a preview without --apply)")
    register.add_argument("--repo", default=".", help="a folder in the source checkout (default: .)")
    register.add_argument("--remote", help="the remote to use (default: upstream, else origin)")
    register.add_argument("--doc", action="append", default=[], help="a Markdown doc of the checkout to link")
    register.add_argument("--note", action="append", default=[], help="a note under knowledge/ to link")
    register.add_argument("--copy-docs", action="store_true", help="also copy the docs into the note folder")
    register.add_argument("--apply", action="store_true", help="write and index; without it, a preview only")

    sync = commands.add_parser("sync", help="pull the notes repo and set up this device now")
    sync.add_argument("--apply-only", action="store_true", help="no pull: set up only, print JSON")

    commands.add_parser("tasks", help="the task calendar and the GitHub worklog: log, add, done, move, list, pull, daily, reviews, todos (scrat tasks --help)")
    commands.add_parser("hook", help="the Claude Code hooks (start, precompact, postcompact, guard, record, failure, finish), "
                        "and the tools ack, verdict, fix, clean (scrat hook --help)")
    commands.add_parser("rules", help="the failure rules: review the shell commands that fail again and again, and "
                        "accept or reject a rule (scrat rules --help)")
    commands.add_parser("org", help="your orgs: list the GitHub owners on this device, add or skip one, and scan its repos "
                        "for missing docs, rules and a map (scrat org --help)")
    commands.add_parser("creds", help="credentials for agents: run, ssh, list, check, grants, add, key-* (scrat creds --help)")

    fresh = commands.add_parser("freshness", help="check the notes against the code and docs (read only)")
    fresh.add_argument("--repo", metavar="KEY", help="only the notes of this repo, such as github.com/owner/name")
    report = commands.add_parser("recall-report", help="the weekly report of the context trace (read only)")
    report.add_argument("--since", type=date.fromisoformat, metavar="YYYY-MM-DD", help="default: 7 days ago")
    notes = commands.add_parser("notes", help="what the notes do not know yet: scan the docs boards and the "
                                "built-in Claude Code memory (read only); build the index notes and their "
                                "Proposals blocks (a preview without --apply)")
    notes.add_argument("action", choices=["scan", "build", "files", "log", "check", "point", "retire-plan", "retire",
                                          "restore"],
                       help="scan: one table for "
                       "each org, the pattern hits (no values) and the next steps; build: the missing index notes and "
                       "the Proposals block of each index note; files REPO: the memory files of one repo to import; "
                       "log SOURCE...: one import log row each; check: the pre-commit secret check of the staged "
                       "files; point: the autoMemoryDirectory of each imported folder (a preview without --apply); "
                       "retire-plan: the notes that are likely outdated, with the reason of each (read only); "
                       "retire PATH: move a note to archive/, out of the search; restore PATH: move it back (a preview "
                       "without --apply)")
    notes.add_argument("--reason", help="retire: why, in one line")
    notes.add_argument("--new-hub", metavar="PATH", help="retire: the note that replaces a design hub note")
    notes.add_argument("items", nargs="*", help="files: the repo (short name, key or folder); log: the source IDs")
    notes.add_argument("--org", help="scan, build: only the repos of this org")
    notes.add_argument("--apply", action="store_true", help="build, point: write; without it, a preview only")
    notes.add_argument("--all", action="store_true", help="files: also the files that are imported")
    notes.add_argument("--action", dest="log_action", choices=["write", "rule", "move", "drop"],
                       help="log: write (the fact is in the target note), rule (a proposed CLAUDE.md line), move (to "
                            "a place outside the notes), drop")
    notes.add_argument("--target", help="log: the note under knowledge/, or the CLAUDE.md of a rule")
    links = commands.add_parser("check-links", help="check the links and decision records of docs repos (read only)")
    links.add_argument("folders", nargs="*", type=Path, help="docs folders (default: each repo of the [docs] table)")

    docs = commands.add_parser("docs", help="get: print the docs folder of a repo, and clone it with gh when it is not "
                               "on this device")
    docs.add_argument("action", choices=["get"])
    docs.add_argument("repo", nargs="?", help="a [docs] key, OWNER/NAME or a repo name (default: the current repo)")
    docs.add_argument("--pull", action="store_true", help="update a docs checkout that is on this device (fast-forward only)")

    commands.add_parser("claims", help="the sessions that edit a checkout on this device now (read only)")
    shared = commands.add_parser("contracts", help="compare the contract files of [contracts] with the copies in the "
                                 "consumer repos (read only); exit code 1 on an old copy")
    shared.add_argument("name", nargs="?", help="only this contract")
    shared.add_argument("--at", nargs="+", type=Path, default=[], metavar="FOLDER", help="worktrees to use in place of "
                        "the checkouts with the same remote")

    evaluated = commands.add_parser("eval", help="the search tests: eval/recall-cases.toml of the notes repo against "
                                    "bm_search in the memory container; Langfuse too with the [trace] credential")
    evaluated.add_argument("--note", default="", help="why this run: one line in eval/results.md")
    evaluated.add_argument("--dry-run", action="store_true", help="print only: no row in eval/results.md, no send")
    judged = commands.add_parser("judge", help="the verdict judge: a rule, then the model of the [judge] channel "
                                 "(off by default); sample (default), candidates, gate")
    judged.add_argument("action", nargs="?", default="sample", choices=["sample", "candidates", "gate", "setup"],
                        help="setup: write the [judge] table (--channel), one test call, the gate candidates")
    judged.add_argument("--channel", choices=["off", "claude-api", "claude-cli"],
                        help="sample, gate: the judge channel of this run (default: SCRAT_JUDGE_CHANNEL, else the "
                             "[judge] table); setup: the channel to turn on; claude-cli uses the Claude Code login, "
                             "no API key")
    judged.add_argument("--limit", type=int, default=20, help="sample: at most this many verdicts")
    judged.add_argument("--dry-run", action="store_true", help="sample, gate: print only, no quality log row, no send")
    judged.add_argument("--credential", default="", help="setup, claude-api: the scrat creds name of the API key")
    judged.add_argument("--local", action="store_true", help="setup: write scrat.local.toml (this device only)")
    judged.add_argument("--no-test", action="store_true", help="setup: no test call")
    publish = commands.add_parser("publish", help="commit and push the notes, the logs and eval/results.md to the "
                                  "private origin of the notes repo")
    publish.add_argument("--dry-run", action="store_true", help="list the files; no commit, no push")
    quality = commands.add_parser("quality", help="the memory quality loop: weekly runs pull, export, eval, report, "
                                  "judge, the clean-up plans and the worklog tasks")
    quality.add_argument("action", choices=["weekly"])
    quality.add_argument("--dry-run", action="store_true", help="no pull, no send, no rows, no worklog change")
    from .quality import KEYS_HELP
    traced = commands.add_parser("trace", help="the self-hosted Langfuse of the context trace (Docker); up, export, "
                                 "rebuild and clean --apply need the [trace] credential", epilog=KEYS_HELP)
    traced.add_argument("action", choices=["up", "down", "ps", "export", "clean", "prune", "rebuild"])
    traced.add_argument("--since", type=date.fromisoformat, metavar="YYYY-MM-DD", help="export: rows from this day on")
    traced.add_argument("--all", action="store_true", help="export: every session again")
    traced.add_argument("--dry-run", action="store_true", help="export: count, send nothing (no keys needed)")
    traced.add_argument("--apply", action="store_true", help="clean, prune, rebuild: do the plan (default: print it)")

    leak = commands.add_parser("leak-scan", help="find the facts of your config in a git repo before you publish it "
                               "(read only); exit code 1 on a finding")
    leak.add_argument("path", type=Path, help="the git repo to scan")
    leak.add_argument("--install-hook", action="store_true", help="first write its pre-push hook: gitleaks, then "
                      "this scan")
    bench = commands.add_parser("bench", help="a benchmark: search (note search on a sample corpus, needs Docker) "
                                "or hooks (hook behavior on fixed test sessions)")
    bench.add_argument("name", choices=["search", "hooks"], help="search: recall@5 and MRR of bm_search; hooks: the "
                       "answers of the finish check and the guards, and the hook times")
    bench.add_argument("--results", type=Path, metavar="FILE", help="add one row to FILE, such as "
                       "benchmarks/results.md of a kit checkout")
    bench.add_argument("--note", default="", help="the note of the row")
    bench.add_argument("--keep", action="store_true", help="keep the temp folder (and for search the Docker stack)")
    bench.add_argument("--dry-run", action="store_true", help="check the cases (and the corpus); run nothing")

    doctor = commands.add_parser("doctor", help="check the parts of scrat on this device (read only)")
    doctor.add_argument("part", nargs="?", choices=["tools", "config", "memory", "hooks"], help="only this part")
    return top


PASS = ("creds", "tasks", "hook", "rules", "org")      # commands with their own options: argparse here would read them


def split_creds(argv):
    """(the top options, the command, its arguments) for a PASS command, else None: argparse would read the
    options of the command, such as --help or --today, as its own."""
    at = 2 if argv[:1] == ["--home"] else 1 if argv[:1] and argv[0].startswith("--home=") else 0
    return (argv[:at], argv[at], argv[at + 1:]) if argv[at:at + 1] and argv[at] in PASS else None


def utf8_io():
    """UTF-8 for stdin, stdout and stderr. On Windows a pipe has the code page of the system (such as cp1252), which
    cannot hold all text of a note: a hook that reads its JSON or prints its context through a pipe would fail."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower().replace("-", "") != "utf8":
            stream.reconfigure(encoding="utf-8")


def need_home():
    """Stop before a command reads or writes a folder that is not a scrat home."""
    from . import repo_map
    if (why := repo_map.missing_home()):
        raise SystemExit(f"scrat: {why}")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    utf8_io()
    if (split := split_creds(argv)) is not None:
        top = parser().parse_args(split[0])
        if top.home:
            os.environ["SCRAT_HOME"] = str(top.home.expanduser().resolve())
        if split[1] != "hook" and not {"-h", "--help"} & set(split[2]):      # the hooks work as before
            need_home()
        if split[1] == "tasks":
            from . import tasks
            tasks.main(split[2])
            return 0
        if split[1] == "hook":
            from . import agent_hook
            return agent_hook.main(split[2])
        if split[1] == "org":
            from . import org
            return org.main(split[2])
        if split[1] == "rules":
            from . import rules
            return rules.main(split[2])
        from . import creds
        creds.main(["scrat creds", *split[2]])
        return 0
    args = parser().parse_args(argv)
    if args.home:
        os.environ["SCRAT_HOME"] = str(args.home.expanduser().resolve())
    if args.command is None:
        parser().print_help()
        return 0
    if args.command == "init":
        from . import init
        print("\n".join(init.init(args.folder, True if args.yes else False if args.no_repo else None)))
        return 0
    if args.command == "doctor":
        from . import doctor
        text, code = doctor.run(args.part)
        print(text)
        return code
    if args.command == "bench":
        if args.name == "hooks":
            from .bench import hooks
            text, total = hooks.run(args.results, args.note, args.keep, args.dry_run)
            print(text)
            return 1 if total and total["correct"] != total["checks"] else 0
        from .bench import search
        print(search.run(args.results, args.note, args.keep, args.dry_run))
        return 0
    if args.command == "check-links":
        from . import check_links
        return check_links.main(args.folders)
    from . import repo_map
    home = repo_map.ROOT
    if not (args.command == "notes" and args.action == "check"):        # the pre-commit secret check reads no config
        need_home()
    if args.command == "install":
        from . import install
        print("\n".join(install.run(home, repo_map.LOCAL_MAP, args.apply, args.replace, args.remove,
                                    args.import_home)))
        return 0
    if args.command == "sync":
        from . import device_sync
        if args.apply_only:
            print(json.dumps({"applied": device_sync.apply(home, repo_map.LOCAL_MAP)}))
        else:
            device_sync.run(home)
            print(device_sync.note({}) or "scrat sync: nothing new")
        return 0
    cfg, _ = repo_map.load_maps()
    if args.command == "leak-scan":
        from . import leak_scan
        if args.install_hook:
            print(f"Wrote {leak_scan.install_hook(args.path, home)}")
        report, code = leak_scan.run(args.path, cfg, home)
        print(report)
        return code
    if args.command in ("eval", "judge", "quality", "trace"):
        from . import quality
        if args.command == "eval":
            print(quality.evaluate(home, cfg, args.note, args.dry_run))
            return 0
        if args.command == "judge" and args.action == "setup":
            from . import judge_setup
            if not args.channel:
                raise SystemExit("Give --channel: claude-cli (the Claude Code login) or claude-api (an API key).")
            lines, code = judge_setup.run(home, args.channel, args.credential, args.local, test=not args.no_test)
            print("\n".join(lines))
            return code
        if args.command == "judge":
            print(quality.judge(cfg, args.action, args.limit, args.dry_run, args.channel))
            return 0
        if args.command == "quality":
            return quality.weekly(home, args.dry_run)
        return quality.trace(home, args.action, args.since, args.all, args.dry_run, args.apply)
    if args.command == "publish":
        from . import publish
        print("\n".join(publish.run(home, args.dry_run)))
        return 0
    if args.command == "claims":
        from . import claims
        claims.clean(cfg)
        print(claims.report(cfg))
        return 0
    if args.command == "contracts":
        from . import contracts
        text, code = contracts.run(cfg, args.name, args.at)
        print(text)
        return code
    if args.command == "docs":
        from . import docs_home
        print("\n".join(docs_home.get(cfg, args.repo, args.pull)))
        return 0
    if args.command == "freshness":
        from . import freshness
        print(freshness.run(cfg, args.repo)[1])
        return 0
    if args.command == "notes":
        if args.action == "retire-plan":
            from . import notes_retire
            print(notes_retire.report(cfg, home))
            return 0
        if args.action in ("retire", "restore"):
            from . import notes_archive
            if len(args.items) != 1:
                raise SystemExit(f"Give one note: scrat notes {args.action} PATH")
            print("\n".join(notes_archive.retire(cfg, home, args.items[0], args.reason, args.apply, args.new_hub)
                            if args.action == "retire" else
                            notes_archive.restore(cfg, home, args.items[0], args.apply)))
            return 0
        if args.action == "point":
            from . import agent_files, notes_pointer
            print("\n".join(notes_pointer.run(cfg, home, agent_files.claude_home(), args.apply)))
            return 0
        if args.action in ("files", "log", "check"):
            from . import agent_files, notes_import
            if args.action == "check":
                lines, code = notes_import.check(Path.cwd())
                print("\n".join(lines)) if lines else None
                return code
            if args.action == "files":
                if len(args.items) != 1:
                    raise SystemExit("Give one repo: scrat notes files REPO")
                print(notes_import.files_report(cfg, home, agent_files.claude_home(), args.items[0], args.all))
                return 0
            _, local = repo_map.load_maps()
            print("\n".join(notes_import.log(cfg, local, home, agent_files.claude_home(), args.items,
                                             args.log_action, args.target)))
            return 0
        if args.action == "build":
            from . import notes_build
            print(notes_build.run(cfg, home, args.apply, args.org))
            return 0
        from . import agent_files, notes_scan
        print(notes_scan.run(cfg, home, agent_files.claude_home(), args.org))
        return 0
    if args.command == "recall-report":
        from . import recall_report
        print(recall_report.run(cfg, args.since))
        return 0
    if args.command == "register":
        from . import register
        print("\n".join(register.run(home, cfg, args.apply, repo=args.repo, remote=args.remote, docs=args.doc,
                                     notes=args.note, copy_docs=args.copy_docs)))
        return 0
    from . import memory
    if args.action == "mcp":
        return memory.mcp(home, cfg)
    if args.action == "up":
        print("\n".join(memory.up(home, cfg, args.client)))
    elif args.action == "index":
        memory.index(home, cfg)
    else:
        memory.smoke(home, cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
