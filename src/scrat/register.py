"""`scrat register`: write the index note of a source repo, knowledge/repos/github.com/OWNER/REPO/index.md.

The note links the Markdown docs that you name (--doc, files in the checkout) and the notes that you name (--note,
paths under knowledge/). Without --apply it shows the files and writes nothing. With --apply it writes them and
indexes the notes again. Only a credential-free GitHub remote is accepted: a remote URL never goes into a note.
"""
from pathlib import Path
import re
import subprocess
from urllib.parse import quote


def git(path, *args):
    return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()


def identity(checkout, remote=None):
    remotes = git(checkout, "remote").splitlines()
    name = remote or next((n for n in ("upstream", "origin") if n in remotes), None)
    name = name or (remotes[0] if len(remotes) == 1 else None)
    if name not in remotes:
        raise SystemExit("Select an existing remote with --remote")
    # Match only a bare GitHub repository: reject credentials, queries and paths
    # containing extra segments rather than writing raw remote URLs to notes.
    url = git(checkout, "remote", "get-url", name).rstrip("/")
    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([a-z0-9-]+)/([a-z0-9_.-]+)",
                         url, re.I)
    if not match:
        raise SystemExit("Expected a credential-free GitHub SSH or HTTPS remote")
    owner, repo = (part.lower() for part in match.groups())
    repo = repo.removesuffix(".git")
    if repo in ("", ".", ".."):
        raise SystemExit("Invalid repository name")
    return f"github.com/{owner}/{repo}"


def plan(home, repo=".", remote=None, docs=(), notes=(), copy_docs=False):
    """{path: bytes} of the files to write."""
    knowledge = Path(home) / "knowledge"
    source = Path(git(repo, "rev-parse", "--show-toplevel")).resolve()
    key = identity(source, remote)
    folder = knowledge / "repos" / key
    if not folder.resolve().is_relative_to(knowledge.resolve()):
        raise SystemExit("Invalid memory destination")
    lines = [f"# Repository memory: {key}", "", f"Project ID: https://{key}", ""]
    copies = {}
    for item in sorted(set(docs)):
        f = (source / item).resolve()
        if not f.is_relative_to(source) or not f.is_file() or f.suffix.lower() != ".md":
            raise SystemExit("Select individual Markdown files inside the source checkout")
        docs_root = Path(git(f.parent, "rev-parse", "--show-toplevel")).resolve()
        docs_id = key if docs_root == source else identity(docs_root)
        rel = f.relative_to(docs_root).as_posix()
        git(docs_root, "ls-files", "--error-unmatch", "--", rel)
        local = f.relative_to(source).as_posix()
        lines.append(f"- `{local}`: https://{docs_id}/blob/HEAD/{quote(rel)}")
        if copy_docs:
            copies[folder / "docs-copy" / local] = f.read_bytes()
    for note in sorted(set(notes)):
        file = (knowledge / note).resolve()
        if not file.is_relative_to(knowledge.resolve()) or not file.is_file() or file.suffix != ".md":
            raise SystemExit("Select an existing knowledge-relative Markdown note")
        lines.append(f"- Basic Memory: `bm_read` in `main`: `{file.relative_to(knowledge.resolve()).as_posix()}`")
    copies[folder / "index.md"] = ("\n".join(lines) + "\n").encode()
    for path in copies:
        if not path.resolve().is_relative_to(folder.resolve()):
            raise SystemExit("Unsafe export destination")
    return copies


def run(home, cfg, apply=False, **options):
    copies = plan(home, **options)
    lines = [("Write: " if apply else "Preview: ") + Path(p).relative_to(home).as_posix() for p in copies]
    if apply:
        for path, data in copies.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        from . import memory
        memory.index(home, cfg)
    return lines
