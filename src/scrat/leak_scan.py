"""`scrat leak-scan PATH`: find the facts of your config in a git repo before you publish it. Standard library only.

The word list comes from your config, never from this code: the org, remote, group and docs repo names, the worklog
and secrets repos, the protected file names, the guarded hosts, the credential names, the device names (the folders
of logs/recall), the home folder name and the git email of the notes repo. The [leak_scan] table of scrat.toml (the
older name [kit_scan] counts too) adds `words`, removes `generic` words, and lists `allow` strings, such as the
public URL of the repo, that a scan ignores.

The scan reads the files that git tracks or will add, every blob in the history, the commit messages, and the branch
and tag names. It prints each finding and exits 1 when it finds one. The author emails of the history are printed as
information: they become public with the repo. `--install-hook` writes a pre-push hook in PATH: gitleaks, then this
scan; a finding stops the push.
"""
from pathlib import Path
import re
import shutil
import subprocess

GENERIC = {"personal", "samples", "skip", "worklog", "agent-memory", "scrat", "scrat-docs", "docs", "users",
           "documents", "working", "home", "knowledge", "tasks"}
HOOK_MARK = "scrat pre-push, written by scrat leak-scan --install-hook"
OLD_MARKS = (HOOK_MARK, "scrat pre-push, written by agent-memory manage.py kit-scan --install-hook")


def table(cfg):
    """The [leak_scan] table, else the older [kit_scan] table."""
    return cfg.get("leak_scan") or cfg.get("kit_scan") or {}


def _parts(value):
    """A repo, path or credential name and each of its parts: "a/b-c" gives "a/b-c", "a", "b-c"."""
    value = str(value).strip().strip("/")
    out = {value} if value else set()
    out.update(p for p in re.split(r"[/\\]", value) if p)
    return out


def words(cfg, devices=(), home="", email=""):
    """The private word list, lower case, from the config and the facts of this machine."""
    found = set()
    for key in ("orgs", "groups"):
        found.update(cfg.get(key, {}))
    for key in cfg.get("remotes", {}):
        found.update(key.split("/")[1:])                     # the owner of "host/owner"; a bare host is generic
    for key in cfg.get("docs", {}):
        found.update(_parts(key.removesuffix("-docs")))
    for repo in cfg.get("docs_repos", {}).values():
        found.update(_parts(repo.removesuffix("-docs")))
    for owner, login in (cfg.get("accounts") or {}).items():
        found.update([owner, str(login)])
    found.update(org["docs"] for org in cfg.get("orgs", {}).values()
                 if isinstance(org, dict) and isinstance(org.get("docs"), str) and org["docs"] != "repo")
    found.update(_parts(cfg.get("worklog", {}).get("repo", "")))
    secrets = cfg.get("secrets", {})
    for key in ("repo", "path", "source", "source_repo", "target"):
        found.update(_parts(secrets.get(key, "")))
    found.update(p for p in secrets.get("protect", []) if not any(c in p for c in "*?[/"))
    guard = cfg.get("ssh_guard", {})
    for value in [*guard.get("hosts", []), *guard.get("creds", [])]:
        found.update(_parts(value))
    found.update(_parts(cfg.get("judge", {}).get("credential", "")))
    found.update([*devices, cfg.get("device", ""), home, email])
    extra = table(cfg)
    found.update(extra.get("words", []))
    generic = GENERIC | {g.lower() for g in extra.get("generic", [])}
    return sorted({w.lower() for w in found if w and len(w) >= 2} - generic, key=lambda w: (-len(w), w))


def pattern(word_list):
    if not word_list:
        return None
    alternation = "|".join(re.escape(w) for w in word_list)
    return re.compile(rf"(?<![A-Za-z0-9])(?:{alternation})(?![A-Za-z0-9])", re.IGNORECASE)


def scan_text(label, text, regex, allow):
    for number, line in enumerate(text.splitlines(), 1):
        for allowed in allow:
            line = re.sub(re.escape(allowed), " ", line, flags=re.IGNORECASE)
        for match in regex.finditer(line):
            yield f"{label}:{number}: {match.group(0)}"


def _git(kit, *args, data=None):
    result = subprocess.run(["git", "-C", str(kit), *args], input=data, capture_output=True)
    return result.stdout if result.returncode == 0 else b""


def _blobs(kit, shas):
    """{sha: bytes} for the blobs among shas, with one git cat-file --batch."""
    if not shas:
        return {}
    raw = _git(kit, "cat-file", "--batch", data="\n".join(shas).encode() + b"\n")
    out, at = {}, 0
    while at < len(raw):
        end = raw.index(b"\n", at)
        sha, kind, size = raw[at:end].split(b" ")[:3]
        start = end + 1
        if kind == b"blob":
            out[sha.decode()] = raw[start:start + int(size)]
        at = start + int(size) + 1
    return out


def scan(kit, word_list, allow):
    """(findings, author emails) for the git repo at kit."""
    kit = Path(kit)
    regex = pattern(word_list)
    if regex is None:
        return [], []
    found = []
    files = _git(kit, "ls-files", "-z", "--cached", "--others", "--exclude-standard").decode().split("\0")
    for name in filter(None, files):
        path = kit / name
        if path.is_file():
            found += scan_text(name, path.read_bytes().decode("utf-8", "replace"), regex, allow)
        found += scan_text("path", name, regex, allow)
    current = {line.split()[1] for line in _git(kit, "ls-files", "-s").decode().splitlines() if line}
    names = {}
    for line in _git(kit, "rev-list", "--objects", "--all").decode().splitlines():
        sha, _, name = line.partition(" ")
        if name and sha not in current:
            names.setdefault(sha, name)
            found += scan_text(f"history path {sha[:7]}", name, regex, allow)
    for sha, data in _blobs(kit, list(names)).items():
        found += scan_text(f"history {names[sha]}@{sha[:7]}", data.decode("utf-8", "replace"), regex, allow)
    for record in _git(kit, "log", "--all", "--format=%H%x00%B%x1e").decode().split("\x1e"):
        sha, _, message = record.strip().partition("\0")
        if sha:
            found += scan_text(f"commit {sha[:7]} message", message, regex, allow)
    refs = _git(kit, "for-each-ref", "--format=%(refname:short)").decode()
    found += scan_text("ref", refs, regex, allow)
    emails = sorted(set(_git(kit, "log", "--all", "--format=%ae%n%ce").decode().split()))
    return found, emails


def install_hook(repo, home, which=shutil.which):
    """Write the pre-push hook of a repo: gitleaks, then scrat leak-scan. Replaces only a hook that a scan wrote."""
    hooks = Path(repo) / _git(repo, "rev-parse", "--git-path", "hooks").decode().strip()
    hook = hooks / "pre-push"
    if hook.exists() and not any(m in hook.read_text(encoding="utf-8", errors="replace") for m in OLD_MARKS):
        raise SystemExit(f"{hook} exists and is not ours: merge it by hand")
    scrat = (which("scrat") or "scrat").replace("\\", "/")
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(f"""#!/bin/sh
# {HOOK_MARK}. A finding stops the push.
root="$(git rev-parse --show-toplevel)" || exit 1
gitleaks git --no-banner --redact "$root" || {{ echo "pre-push: gitleaks found a secret" >&2; exit 1; }}
"{scrat}" --home "{Path(home).as_posix()}" leak-scan "$root" || {{ echo "pre-push: leak-scan found facts of your config" >&2; exit 1; }}
""", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    return hook


def run(target, cfg, home):
    """(the report, the exit code) for `scrat leak-scan`."""
    logs = Path(home) / "logs" / "recall"
    devices = [p.name for p in logs.iterdir() if p.is_dir()] if logs.is_dir() else []
    email = _git(home, "config", "user.email").decode().strip()
    word_list = words(cfg, devices, Path.home().name, email)
    found, emails = scan(target, word_list, table(cfg).get("allow", []))
    lines = [*found, f"leak-scan: {len(found)} finding(s), {len(word_list)} words of your config checked"]
    if emails:
        lines.append("Author emails in the history (public with the repo): " + ", ".join(emails))
    return "\n".join(lines), (1 if found else 0)
