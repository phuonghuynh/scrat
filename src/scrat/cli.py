"""The `scrat` command. Each part of the kit adds its sub-command here as it arrives."""
import argparse
import sys

from . import __version__


def parser():
    top = argparse.ArgumentParser(prog="scrat", description="Memory and guard rails for coding agents, kept in git.")
    top.add_argument("--version", action="version", version=f"scrat {__version__}")
    top.add_subparsers(dest="command", metavar="COMMAND")
    return top


def main(argv=None):
    args = parser().parse_args(argv)
    if args.command is None:
        parser().print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
