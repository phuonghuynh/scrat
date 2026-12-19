"""Generic scan of the files that git tracks or will add (not the ignored ones): IPv4 addresses and email addresses.
CI runs it on each push and pull request.

Allowed: loopback and "any" addresses, the documentation ranges of RFC 5737, version strings after a colon (such as
an image tag `server:26.3.62.3`), and emails at example domains, the reserved test names of RFC 2606
(.test, .example, .invalid, .localhost) or GitHub noreply. A line with `scan: allow` is
skipped. Run: uv run --no-project python tools/scan_generic.py [path]
"""
import ipaddress
from pathlib import Path
import re
import subprocess
import sys

IPV4 = re.compile(r"(?<![\w.:-])(\d{1,3}(?:\.\d{1,3}){3})(?![\w.-])")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})")
DOC_NETS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]
ALLOWED_IPS = {"127.0.0.1", "0.0.0.0"}
ALLOWED_DOMAINS = re.compile(r"(^|\.)(example\.(com|org|net)|users\.noreply\.github\.com|noreply\.github\.com"
                             r"|[a-z0-9-]+\.(test|example|invalid|localhost))$",          # RFC 2606 names
                             re.IGNORECASE)
GIT_HOSTS = {"github.com", "gitlab.com", "bitbucket.org"}   # git@github.com:owner/repo is a remote, not an email


def tracked_files(root):
    command = ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    out = subprocess.run(command, capture_output=True, check=True).stdout
    return [root / p for p in out.decode().split("\0") if p]


def bad_ip(text):
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False                                  # 999.1.1.1 and the like: not an address
    return text not in ALLOWED_IPS and not any(ip in net for net in DOC_NETS)


def findings(path, text):
    for number, line in enumerate(text.splitlines(), 1):
        if "scan: allow" in line:
            continue
        for match in IPV4.finditer(line):
            if bad_ip(match.group(1)):
                yield f"{path}:{number}: IP address {match.group(1)}"
        for match in EMAIL.finditer(line):
            domain = match.group(1)
            if not ALLOWED_DOMAINS.search(domain) and domain.lower() not in GIT_HOSTS:
                yield f"{path}:{number}: email {match.group(0)}"


def main(argv):
    root = Path(argv[0] if argv else ".").resolve()
    found = []
    for path in tracked_files(root):
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue                                  # binary or missing: gitleaks covers secrets in these
        found += findings(path.relative_to(root), text)
    for line in found:
        print(line)
    print(f"scan_generic: {len(found)} finding(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
