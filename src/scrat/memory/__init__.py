"""The local search stack: Basic Memory in Docker over the notes folder of the home, and its MCP server.

`scrat memory up` starts the stack, indexes the notes and registers the MCP server `basic-memory` in Claude Code
or Codex. The registration calls `scrat --home HOME memory mcp`, so a kit upgrade does not break it.
"""
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
COMPOSE_FILE = HERE / "compose.yaml"
SMOKE = HERE / "smoke.py"
DEFAULT_PROJECT = "scrat-memory"
CLIENTS = ("claude", "codex")


def project_name(cfg):
    return cfg.get("memory", {}).get("compose_project", DEFAULT_PROJECT)


def compose(home, cfg):
    """The docker compose command of the stack, with the home as the project folder."""
    return ["docker", "compose", "-f", str(COMPOSE_FILE), "--project-directory", str(home), "-p", project_name(cfg)]


def exec_memory(home, cfg, *args):
    return [*compose(home, cfg), "exec", "-T", "memory", *args]


def mcp_command(home, which=shutil.which):
    """The command that a client starts for the MCP server: the scrat command of this device."""
    return [which("scrat") or "scrat", "--home", str(home), "memory", "mcp"]


def register(client, home, run=subprocess.run, which=shutil.which):
    """Register the MCP server `basic-memory` in a client. Returns one line. Refuses another registration."""
    exe = which(client)
    if not exe:
        raise SystemExit(f"Install {client}, then run `scrat memory up --client {client}` again.")
    existing = run([exe, "mcp", "get", "basic-memory"], capture_output=True, text=True)
    if existing.returncode == 0:
        if str(home) not in existing.stdout.replace("\\\\", "\\"):
            raise SystemExit(f"{client} has another basic-memory MCP server. Review it, remove it with "
                             f"`{client} mcp remove basic-memory`, then run this command again.")
        return f"{client}: basic-memory is already registered"
    flags = ["--scope", "user"] if client == "claude" else []
    run([exe, "mcp", "add", *flags, "basic-memory", "--", *mcp_command(home, which)], check=True)
    return f"{client}: basic-memory registered"


def up(home, cfg, client="none", run=subprocess.run, which=shutil.which):
    """Start the stack, index the notes, register the clients. Returns the report lines."""
    (Path(home) / "knowledge").mkdir(parents=True, exist_ok=True)
    run([*compose(home, cfg), "up", "-d", "--wait"], check=True)
    if run(exec_memory(home, cfg, "test", "-d", "/notes"), capture_output=True).returncode != 0:
        # The notes folder was made again while the stack ran (such as a new `scrat init` of the same home): the
        # container still mounts the deleted folder, and `up` sees no change. A new container mounts the new one.
        run([*compose(home, cfg), "up", "-d", "--wait", "--force-recreate", "memory"], check=True)
    run(exec_memory(home, cfg, "basic-memory", "project", "index", "main"), check=True)
    lines = [f"The search stack is up (project {project_name(cfg)}), the notes of {Path(home) / 'knowledge'} are indexed."]
    for name in CLIENTS:
        if client in (name, "both"):
            lines.append(register(name, home, run, which))
    return lines


def index(home, cfg, run=subprocess.run):
    run(exec_memory(home, cfg, "basic-memory", "project", "index", "main"), check=True)


def smoke(home, cfg, run=subprocess.run):
    run(exec_memory(home, cfg, "python", "-"), input=SMOKE.read_bytes(), check=True)


def mcp(home, cfg):
    """Run the MCP server over stdio: the client talks to Basic Memory in the container."""
    command = exec_memory(home, cfg, "basic-memory", "mcp")
    if sys.platform == "win32":                  # no exec on Windows: wait for the child, keep its exit code
        return subprocess.run(command).returncode
    import os
    os.execvp(command[0], command)
