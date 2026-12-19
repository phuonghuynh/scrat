"""scrat: memory and guard rails for coding agents, kept in git."""
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("scrat")
except PackageNotFoundError:  # run from a source tree with no install
    __version__ = "0.0.0"
