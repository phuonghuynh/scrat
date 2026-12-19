"""`scrat creds ssh NAME [--timeout S] -- REMOTE COMMAND`: one short command on the SSH host of a credential.

The credential has three keys, found by suffix: `*_SSH_HOST`, `*_SSH_USER` and `*_SSH_KEY_B64` (the private key,
base64 on one line). A value may stand in one pair of quotes, as in a dotenv file. The key goes from the
decrypted value through stdin into a private ssh-agent: its own socket in a new 0700 folder, with an
`ssh-add -t` life. It never goes into a file. ssh then runs with no user config (-F none), the known_hosts
check, batch mode and short time limits. The box runs the command inside
`timeout -k 5 S sh -c`, so a stopped local ssh does not leave it running. The output masks the key value. The
agent and the folder go away at the end. macOS and Linux only. Standard library only; the catalog, decrypt,
mask and use-log helpers come from scrat.creds (passed in as `c`).
"""
import base64
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote

SUFFIXES = ("_SSH_HOST", "_SSH_USER", "_SSH_KEY_B64")
DEFAULT_SECONDS, MAX_SECONDS = 20, 60
SSH_OPTIONS = ["-F", "none", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10",
               "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2", "-o", "IdentitiesOnly=yes",
               "-o", "LogLevel=ERROR"]
USAGE = "usage: scrat creds ssh NAME [--timeout SECONDS] -- REMOTE COMMAND"


def parse(words):
    """(name, seconds, remote words) from the words after `ssh`, or None."""
    if "--" not in words:
        return None
    split = words.index("--")
    head, remote = words[:split], words[split + 1:]
    if not head or not remote:
        return None
    name, rest, value = head[0], head[1:], str(DEFAULT_SECONDS)
    if len(rest) == 2 and rest[0] == "--timeout":
        value = rest[1]
    elif len(rest) == 1 and rest[0].startswith("--timeout="):
        value = rest[0].split("=", 1)[1]
    elif rest:
        return None
    return (name, int(value), remote) if value.isdigit() else None


def unquote(value):
    """A dotenv value in one pair of quotes, KEY="v" or KEY='v', is v."""
    value = value.strip()
    if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def values_of(c, name):
    """{suffix: value} of one agent-tier name, with the same checks as scrat creds run."""
    store, catalog, _ = c.paths()
    entries, problems = c.load_catalog(catalog)
    if problems:
        c.die("the catalog has problems; run scrat creds check")
    entry = next((e for e in entries if e.name == name), None) or \
        c.die(f"{name}: not in the catalog. Run scrat creds list, or ask the owner.")
    if entry.tier != "agent":
        c.die(f"{name}: tier {entry.tier}. Only the owner uses it: ask the owner to do this step.")
    keys = {}
    for suffix in SUFFIXES:
        found = [k for k in entry.keys if k.endswith(suffix)]
        if len(found) != 1:
            c.die(f"{name}: scrat creds ssh needs one key that ends with {suffix}")
        keys[suffix] = found[0]
    if not (store / entry.file).is_file():
        c.die(f"{entry.file} is not in {store}. Pull the secrets repo, or run scrat creds check.")
    pairs = c.decrypt(store, entry.file)
    missing = [k for k in keys.values() if k not in pairs]
    if missing:
        c.die(f"{', '.join(missing)} not in {entry.file}. Run scrat creds check.")
    return {suffix: unquote(pairs[key]) for suffix, key in keys.items()}


def private_folder():
    """A new 0700 folder whose socket path fits the Unix limit (104 bytes on macOS)."""
    folder = tempfile.mkdtemp(prefix="creds-ssh-")
    if len(folder) > 80 and Path("/tmp").is_dir():
        os.rmdir(folder)
        folder = tempfile.mkdtemp(prefix="creds-ssh-", dir="/tmp")
    return folder


def start_agent(sock, env):
    agent = subprocess.Popen(["ssh-agent", "-D", "-a", sock], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, env=env)
    for _ in range(50):
        if Path(sock).exists() or agent.poll() is not None:
            break
        time.sleep(0.1)
    return agent


def run_masked(c, command, env, secret, limit):
    """Run command with stdin passed on; mask secret in its output. Stop it after limit seconds (exit 124)."""
    masks = sorted({secret.encode(), quote(secret, safe="").encode()}, key=len, reverse=True)
    child = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    pumps = [threading.Thread(target=c.pump, args=(child.stdout, sys.stdout.buffer, masks)),
             threading.Thread(target=c.pump, args=(child.stderr, sys.stderr.buffer, masks))]
    for thread in pumps:
        thread.start()
    try:
        code = child.wait(timeout=limit)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()
        print(f"scrat creds: ssh stopped after {limit} s", file=sys.stderr)
        code = 124
    except KeyboardInterrupt:
        child.terminate()
        code = child.wait()
    for thread in pumps:
        thread.join()
    return code


def main(c, argv):
    """argv: the argv of scrat creds, with argv[1] == 'ssh'."""
    name, seconds, remote = parse(argv[2:]) or c.die(USAGE)
    if not 1 <= seconds <= MAX_SECONDS:
        c.die(f"--timeout is 1 to {MAX_SECONDS} seconds: a long command does not belong on the prod box")
    if os.name == "nt":
        c.die("scrat creds ssh needs a private ssh-agent socket: macOS and Linux only")
    for tool in ("ssh", "ssh-agent", "ssh-add"):
        shutil.which(tool) or c.die(f"{tool} is not on the PATH")
    values = values_of(c, name)
    try:
        key = base64.b64decode(values["_SSH_KEY_B64"], validate=True)
    except ValueError:
        c.die(f"{name}: the *_SSH_KEY_B64 value is not base64 on one line")
    if not key.endswith(b"\n"):
        key += b"\n"
    env = {k: v for k, v in os.environ.items() if not k.startswith("SOPS_AGE_KEY") and k != "SSH_AGENT_PID"}
    env["SSH_ASKPASS_REQUIRE"] = "never"
    folder, agent, code = private_folder(), None, 1
    try:
        sock = str(Path(folder) / "agent")
        agent = start_agent(sock, env)
        if not Path(sock).exists():
            c.die("ssh-agent did not start")
        env["SSH_AUTH_SOCK"] = sock
        added = subprocess.run(["ssh-add", "-q", "-t", str(seconds + 30), "-"], input=key, env=env,
                               capture_output=True, timeout=15)
        key = None
        if added.returncode != 0:
            c.die(f"ssh-add could not load the key of {name} (a passphrase, or a bad value). Ask the owner.")
        listed = subprocess.run(["ssh-add", "-L"], env=env, capture_output=True, text=True, timeout=10)
        public = [line for line in listed.stdout.splitlines() if line.strip()]
        if listed.returncode != 0 or len(public) != 1:
            c.die("the private ssh-agent holds no key")
        pub = Path(folder) / "key.pub"                 # the public key only: ssh picks the agent key with it
        pub.write_text(public[0] + "\n", encoding="utf-8")
        target = f"{values['_SSH_USER']}@{values['_SSH_HOST']}"
        wrapped = f"timeout -k 5 {seconds} sh -c {shlex.quote(' '.join(remote))}"
        code = run_masked(c, ["ssh", *SSH_OPTIONS, "-i", str(pub), target, wrapped], env, values["_SSH_KEY_B64"],
                          seconds + 20)
    finally:
        if agent:
            agent.terminate()
            try:
                agent.wait(timeout=5)
            except subprocess.TimeoutExpired:
                agent.kill()
        shutil.rmtree(folder, ignore_errors=True)
    c.log_use(c.paths()[2], [name], ["ssh"], code)
    sys.exit(code)
