"""Credentials for agents: `scrat creds`. The values are SOPS files in a private secrets repo; the catalog note
knowledge/secrets/catalog.md holds the references (names, keys, tier, purpose), never a value. The [secrets]
table of scrat.toml names the secrets repo (repo, path), the catalog, the source and target files, the protected
file names and the key-store service.

  scrat creds list                          names, tiers, keys and purpose (no values)
  scrat creds run NAME[,NAME...] -- CMD     CMD gets the keys of each NAME in its environment; output is masked
  scrat creds run --today NAME -- CMD       the same; the guard prompt also offers a day grant: no more guard
                                           prompts for NAME in this session until 23:59 (hooks/creds_grants.py)
  scrat creds grants [--revoke [NAME ...]]  the day grants of this device; --revoke ends them (all, or the names)
  scrat creds ssh NAME [--timeout S] -- CMD one short CMD on the SSH host of NAME (keys *_SSH_HOST, *_SSH_USER,
                                           *_SSH_KEY_B64); the key stays in a private ssh-agent (hooks/creds_ssh.py)
  scrat creds check [--decrypt]           catalog against the files, the recipients and the key; --decrypt
                                           also decrypts each file and counts its keys (prints no value)
  scrat creds add                           a person, in a terminal: add one credential to the plain-text source
                                           (the `source` file of [secrets]) and the catalog; can push and start
                                           the encrypt workflow
  scrat creds key-import --file PATH        owner only: put the age key of PATH into the OS credential store
  scrat creds key-remove                    owner only: take it out again
  scrat creds key-setup [--remove]          owner only: set the user variable SOPS_AGE_KEY_CMD, so sops in the
                                           owner's own terminals reads the key from the OS credential store
  scrat creds key-cmd                       for sops only (through SOPS_AGE_KEY_CMD): prints the key to a pipe;
                                           refuses in agent sessions and on a screen

The age key comes from the OS credential store (Windows Credential Manager, macOS Keychain), service
`key_service` of [secrets] (default scrat-sops). Without it, sops uses its own key lookup (SOPS_AGE_KEY_FILE or its default key file).
The values go to the child process only: never to this script's output, a file or the use log.
"""
import argparse
from dataclasses import dataclass
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
from urllib.parse import quote

from . import repo_map

KEYRING_USER = "age-key"
TIERS = ("agent", "owner")
MIN_MASK = 4                      # shorter values (such as a 3-digit customer ID) are not masked
MASK = b"***"
AGE_SECRET = re.compile(r"AGE-SECRET-KEY-1[0-9A-Z]+")
ENC_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=ENC\[")


@dataclass
class Entry:
    name: str
    file: str
    keys: list
    tier: str
    purpose: str
    rotate_by: str


def die(message, code=2):
    print(f"scrat creds: {message}", file=sys.stderr)
    sys.exit(code)


def settings():
    return repo_map.load_maps()[0].get("secrets", {})


def keyring_service():
    return settings().get("key_service", "scrat-sops")


def paths(need_store=True):
    """(the secrets checkout, the catalog note, the state folder for the use log). The checkout is None when the
    config has none and need_store is False."""
    cfg, _ = repo_map.load_maps()
    sec = cfg.get("secrets", {})
    work_root = Path(cfg.get("work_root", Path.home())).expanduser()
    store = os.environ.get("SCRAT_SECRETS_DIR") or (work_root / sec["path"] if sec.get("path") else None)
    if store is None and need_store:
        die("set `path` of [secrets] in scrat.toml: the checkout of your secrets repo, under work_root")
    catalog = os.environ.get("SCRAT_SECRETS_CATALOG") or repo_map.ROOT / sec.get("catalog", "knowledge/secrets/catalog.md")
    state = Path(os.environ.get("SCRAT_SECRETS_STATE") or Path.home() / ".claude" / "state" / "secrets")
    return (Path(store) if store else None), Path(catalog), state


def load_catalog(path):
    """The rows of the Markdown table whose header has Name, File, Keys and Tier. Returns (entries, problems)."""
    if not path.is_file():
        die(f"no catalog note at {path}")
    entries, problems, header = [], [], None
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.startswith("|"):
            header = None
            continue
        cells = [c.replace("`", "").strip() for c in line.strip().strip("|").split("|")]
        if header is None:
            header = [c.lower() for c in cells]
            continue
        if set(line) <= set("|-: ") or not {"name", "file", "keys", "tier"} <= set(header):
            continue
        row = dict(zip(header, cells))
        keys = [k for k in re.split(r"[,\s]+", row.get("keys", "")) if k]
        entry = Entry(row["name"], row["file"], keys, row["tier"].lower(), row.get("purpose", ""),
                      row.get("rotate by", ""))
        if not re.fullmatch(r"[a-z0-9][a-z0-9/_.-]*", entry.name):
            problems.append(f"line {number}: bad name {entry.name!r}")
        elif any(e.name == entry.name for e in entries):
            problems.append(f"line {number}: {entry.name} is listed twice")
        if entry.tier not in TIERS:
            problems.append(f"line {number}: {entry.name}: tier must be one of {', '.join(TIERS)}")
        if not re.fullmatch(r"[\w.-]+\.enc\.env", entry.file):
            problems.append(f"line {number}: {entry.name}: file must be NAME.enc.env")
        if not keys or any(not re.fullmatch(r"[A-Z][A-Z0-9_]*", k) for k in keys):
            problems.append(f"line {number}: {entry.name}: keys must be KEY_NAMES, comma separated")
        entries.append(entry)
    return entries, problems


def file_keys(path):
    """Key names of a SOPS dotenv file, read without the key: SOPS leaves the names readable."""
    return [m.group(1) for line in path.read_text(encoding="utf-8").splitlines()
            if (m := ENC_LINE.match(line)) and not m.group(1).startswith("sops_")]


def recipients(store):
    text = (store / ".sops.yaml").read_text(encoding="utf-8") if (store / ".sops.yaml").is_file() else ""
    return sorted(set(re.findall(r"\bage1[0-9a-z]{58}\b", text)))


def keyring_key():
    if os.environ.get("SCRAT_SECRETS_NO_KEYRING"):
        return None
    try:
        import keyring
        return keyring.get_password(keyring_service(), KEYRING_USER)
    except Exception:
        return None


def sops_binary():
    return shutil.which("sops") or die("sops is not installed (Windows: winget install SecretsOPerationS.SOPS; "
                                       "macOS: brew install sops)")


def decrypt(store, file):
    """The KEY=value pairs of one file, held in memory only."""
    env = {k: v for k, v in os.environ.items() if k != "SOPS_AGE_KEY"}
    key = keyring_key()
    if key:                             # the key from the store only: no key file, no key-cmd (it refuses here)
        env = {k: v for k, v in env.items() if k not in ("SOPS_AGE_KEY_FILE", "SOPS_AGE_KEY_CMD")}
        env["SOPS_AGE_KEY"] = key
    out = subprocess.run([sops_binary(), "decrypt", str(store / file)], env=env, capture_output=True, timeout=120)
    if out.returncode != 0:
        reason = out.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or ["no message"]
        die(f"sops could not decrypt {file}: {reason[0][:200]}. Run scrat creds check.")
    pairs = {}
    for line in out.stdout.decode("utf-8").splitlines():
        if line and not line.startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            pairs[name] = value
    return pairs


def pump(source, target, secrets):
    for line in iter(source.readline, b""):
        for secret in secrets:
            line = line.replace(secret, MASK)
        target.write(line)
        target.flush()


def log_use(state, names, command, code):
    now = datetime.now().astimezone()
    state.mkdir(parents=True, exist_ok=True)
    row = {"time": now.isoformat(timespec="seconds"), "names": names, "command": Path(command[0]).name,
           "folder": Path.cwd().name, "exit": code}
    with open(state / f"use-{now:%Y-%m}.jsonl", "a", encoding="utf-8") as out:
        out.write(json.dumps(row) + "\n")


def run(names, command):
    store, catalog, state = paths()
    entries, problems = load_catalog(catalog)
    if problems:
        die("the catalog has problems; run scrat creds check")
    by_name = {e.name: e for e in entries}
    wanted = {}
    for name in names:
        entry = by_name.get(name) or die(f"{name}: not in the catalog. Run scrat creds list, or ask the owner.")
        if entry.tier != "agent":
            die(f"{name}: tier {entry.tier}. Only the owner uses it: ask the owner to do this step.")
        wanted.setdefault(entry.file, []).extend(entry.keys)
    values = {}
    for file, keys in wanted.items():
        if not (store / file).is_file():
            die(f"{file} is not in {store}. Pull the secrets repo, or run scrat creds check.")
        pairs = decrypt(store, file)
        for key in keys:
            if key not in pairs:
                die(f"{key} is not in {file}. Run scrat creds check.")
            values[key] = pairs[key]
    env = {k: v for k, v in os.environ.items() if not k.startswith("SOPS_AGE_KEY")}
    env.update(values)
    masks = {form.encode() for v in values.values() if len(v) >= MIN_MASK for form in (v, quote(v, safe=""))}
    masks = sorted(masks, key=len, reverse=True)
    executable = shutil.which(command[0]) or command[0]
    try:
        child = subprocess.Popen([executable, *command[1:]], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as error:
        die(f"could not start {command[0]}: {error.strerror}")
    pumps = [threading.Thread(target=pump, args=(child.stdout, sys.stdout.buffer, masks)),
             threading.Thread(target=pump, args=(child.stderr, sys.stderr.buffer, masks))]
    for thread in pumps:
        thread.start()
    try:
        code = child.wait()
    except KeyboardInterrupt:
        child.terminate()
        code = child.wait()
    for thread in pumps:
        thread.join()
    log_use(state, names, command, code)
    sys.exit(code)


def list_entries():
    _, catalog, _ = paths()
    entries, problems = load_catalog(catalog)
    for entry in entries:
        print(f"{entry.name:28} {entry.tier:6} {', '.join(entry.keys)}\n{'':35}{entry.purpose}")
    if problems:
        print(f"The catalog has {len(problems)} problems: run scrat creds check.")


def day_grants(revoke):
    """List the day grants of this device, or end them (revoke: [] for all, or the names)."""
    from . import creds_grants
    if revoke is not None:
        ended = creds_grants.revoke(revoke)
        print(f"Ended {len(ended)} day grants" + (f": {', '.join(sorted({g['name'] for g in ended}))}." if ended
                                                    else "."))
        return
    rows = creds_grants.active()
    for row in rows:
        print(f"{row['name']:28} session {row['session'][:8]}  until {row['until']}  since {row.get('since', '?')}")
    print(f"{len(rows)} day grants. End them: scrat creds grants --revoke [NAME ...]")


def check(decrypt_files):
    store, catalog, _ = paths()
    entries, problems = load_catalog(catalog)
    notes = []
    if not store.is_dir():
        repo = settings().get("repo")
        problems.append(f"no secrets checkout at {store}" + (f" (gh repo clone {repo} {store})" if repo else ""))
    listed = {}
    for entry in entries:
        path = store / entry.file
        if store.is_dir() and not path.is_file():
            problems.append(f"{entry.name}: {entry.file} is not in {store}")
            continue
        if path.is_file():
            present = set(file_keys(path))
            missing = [k for k in entry.keys if k not in present]
            if missing:
                problems.append(f"{entry.name}: not in {entry.file}: {', '.join(missing)}")
        listed.setdefault(entry.file, set()).update(entry.keys)
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry.rotate_by) and date.fromisoformat(entry.rotate_by) <= date.today():
            notes.append(f"{entry.name}: rotate by {entry.rotate_by} has passed")
    for path in sorted(store.glob("*.enc.env")) if store.is_dir() else []:
        extra = [k for k in file_keys(path) if k not in listed.get(path.name, set())]
        if extra:
            notes.append(f"{path.name}: keys with no catalog row: {', '.join(extra)}")
    keys = recipients(store) if store.is_dir() else []
    source = ("OS credential store" if keyring_key() else
              "SOPS_AGE_KEY_FILE" if os.environ.get("SOPS_AGE_KEY_FILE") else "sops default key file, if any")
    from . import sops_key
    terminals = "set (key-setup)" if "key-cmd" in (sops_key.user_variable() or "") else "not set"
    print(f"Catalog: {catalog} ({len(entries)} entries)\nStore: {store}\nRecipients: {', '.join(keys) or 'none'}\n"
          f"Age key on this device: {source}\nsops: {shutil.which('sops') or 'not installed'}\n"
          f"sops in your own terminals ({sops_key.VARIABLE}): {terminals}")
    if decrypt_files and store.is_dir() and not problems:
        for path in sorted(store.glob("*.enc.env")):
            print(f"Decrypted {path.name}: {len(decrypt(store, path.name))} keys")
    for line in notes:
        print(f"Note: {line}")
    for line in problems:
        print(f"Problem: {line}")
    sys.exit(1 if problems else 0)


def key_import(file):
    import keyring
    text = Path(file).read_text(encoding="utf-8")
    found = AGE_SECRET.findall(text)
    if len(found) != 1:
        die(f"{file}: expected one age secret key, found {len(found)}")
    keyring.set_password(keyring_service(), KEYRING_USER, found[0])
    public = re.search(r"#\s*public key:\s*(age1[0-9a-z]{58})", text)
    store, _, _ = paths()
    print(f"Stored the age key in {type(keyring.get_keyring()).__name__}, service {keyring_service()}.")
    if public:
        known = public.group(1) in recipients(store)
        print(f"Public key: {public.group(1)} ({'a recipient' if known else 'NOT a recipient'} in .sops.yaml)")


def key_remove():
    import keyring
    try:
        keyring.delete_password(keyring_service(), KEYRING_USER)
        print("Removed the age key from the OS credential store.")
    except keyring.errors.PasswordDeleteError:
        print("No age key in the OS credential store.")


def key_cmd():
    from . import sops_key
    reason = sops_key.refuse_reason()
    if reason:
        die(f"key-cmd refused: {reason}.", 1)
    key = keyring_key() or die("no age key in the OS credential store: run scrat creds key-import", 1)
    sys.stdout.write(key + "\n")


def key_setup(remove):
    from . import sops_key
    if not remove and not keyring_key():
        die("no age key in the OS credential store: run scrat creds key-import first")
    value = None if remove else sops_key.command_value(repo_map.ROOT)
    where = sops_key.set_user_variable(value)
    print(f"{'Removed' if remove else 'Set'} {sops_key.VARIABLE}: {where}." + (f"\nValue: {value}" if value else ""))
    if not remove:
        print("Open a new terminal, then sops decrypts with the key from the OS credential store. "
              "Agent sessions cannot use it: there, key-cmd refuses.")


def add_entry():
    from . import creds_add
    cfg, _ = repo_map.load_maps()
    settings = cfg.get("secrets", {})
    work_root = Path(cfg.get("work_root", Path.home())).expanduser()
    if not (os.environ.get("SCRAT_SECRETS_SOURCE") or settings.get("source")) or not settings.get("target"):
        die("set `source` (the plain-text file, under work_root) and `target` (NAME.enc.env) of [secrets] in scrat.toml")
    source = Path(os.environ.get("SCRAT_SECRETS_SOURCE") or work_root / settings["source"])
    _, catalog, _ = paths(need_store=False)
    entries, _ = load_catalog(catalog)
    creds_add.add(source, settings["target"], catalog, {e.name for e in entries}, settings)


def main(argv):
    if len(argv) > 1 and argv[1] == "ssh":            # one short command on an SSH host: hooks/creds_ssh.py
        from . import creds_ssh
        creds_ssh.main(sys.modules[__name__], argv)
    if len(argv) > 1 and argv[1] == "run":
        if "--" not in argv or argv.index("--") < 3 or argv.index("--") == len(argv) - 1:
            die("usage: scrat creds run NAME[,NAME...] -- COMMAND [ARGS...]")
        split = argv.index("--")
        names = [n for part in argv[2:split] if part != "--today" for n in part.split(",") if n]
        if not names:
            die("usage: scrat creds run [--today] NAME[,NAME...] -- COMMAND [ARGS...]")
        run(names, argv[split + 1:])
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list")
    sub.add_parser("check").add_argument("--decrypt", action="store_true")
    sub.add_parser("grants").add_argument("--revoke", nargs="*", metavar="NAME")
    sub.add_parser("add")
    sub.add_parser("key-import").add_argument("--file", required=True)
    sub.add_parser("key-remove")
    sub.add_parser("key-setup").add_argument("--remove", action="store_true")
    sub.add_parser("key-cmd")
    args = parser.parse_args(argv[1:])
    {"list": list_entries, "check": lambda: check(args.decrypt), "grants": lambda: day_grants(args.revoke),
     "add": add_entry,
     "key-import": lambda: key_import(args.file), "key-remove": key_remove,
     "key-setup": lambda: key_setup(args.remove), "key-cmd": key_cmd}[args.action]()


if __name__ == "__main__":
    main(sys.argv)
