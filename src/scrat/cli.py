"""The `scrat` command. Each part of the kit adds its sub-command here as it arrives.

`--home PATH` names the notes repo for this run. It sets SCRAT_HOME before a part loads its config.
"""
import argparse
import os
from pathlib import Path
import sys

from . import __version__


def parser():
    top = argparse.ArgumentParser(prog="scrat", description="Memory and guard rails for coding agents, kept in git.")
    top.add_argument("--version", action="version", version=f"scrat {__version__}")
    top.add_argument("--home", type=Path, help="the notes repo (default: SCRAT_HOME, else the nearest folder "
                     "upward with scrat.toml, else ~/agent-memory)")
    commands = top.add_subparsers(dest="command", metavar="COMMAND")
    memory = commands.add_parser("memory", help="the local search stack: Basic Memory in Docker, and its MCP server")
    memory.add_argument("action", choices=["up", "index", "test", "mcp"],
                        help="up: start, index, register; index: index the notes again; test: the smoke test; "
                             "mcp: the MCP server over stdio (clients start it)")
    memory.add_argument("--client", choices=["claude", "codex", "both", "none"], default="none",
                        help="up: register the MCP server in this client (default: none)")
    doctor = commands.add_parser("doctor", help="check the parts of scrat on this device (read only)")
    doctor.add_argument("part", nargs="?", choices=["tools", "config", "memory"], help="only this part")
    return top


def main(argv=None):
    args = parser().parse_args(argv)
    if args.home:
        os.environ["SCRAT_HOME"] = str(args.home.expanduser().resolve())
    if args.command is None:
        parser().print_help()
        return 0
    if args.command == "doctor":
        from . import doctor
        text, code = doctor.run(args.part)
        print(text)
        return code
    from . import memory, repo_map
    cfg, _ = repo_map.load_maps()
    if args.action == "mcp":
        return memory.mcp(repo_map.ROOT, cfg)
    if args.action == "up":
        print("\n".join(memory.up(repo_map.ROOT, cfg, args.client)))
    elif args.action == "index":
        memory.index(repo_map.ROOT, cfg)
    else:
        memory.smoke(repo_map.ROOT, cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
