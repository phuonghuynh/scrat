"""Tests of the prod SSH guard (ssh_guard.py) and of `scrat creds ssh` (creds_ssh.py).

The guard tests use a fixed alias table, not the ssh config. The creds.py ssh tests use a temp age key, a temp
SOPS file and fake ssh, ssh-agent and ssh-add programs; they need sops and age-keygen and are skipped without
them or on Windows. Run with `uv run --script hooks/test_ssh_guard.py`.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
from scrat import creds_ssh, ssh_guard

CFG = {"ssh_guard": {"hosts": ["203.0.113.10", "acme-prod1"], "creds": ["acme/prod-ssh"]}}

ALIASES = {"prod": "203.0.113.10"}
BOX = "timeout 40 ssh -o BatchMode=yes -o ConnectTimeout=10 -i ~/.ssh/k ubuntu@203.0.113.10 "
RO = 'PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=15s"'
DB = BOX + "'timeout -k 5 20 docker exec -i -e " + RO + " app-postgres psql -X -U postgres -d app_db"


def decide(command, tool="Bash", prior=None):
    return ssh_guard.decide({"tool_name": tool, "tool_input": {"command": command}}, CFG, prior,
                            resolve=lambda host: ALIASES.get(host, host))


def decision(command, tool="Bash", prior=None):
    out = decide(command, tool, prior)
    return out["hookSpecificOutput"]["permissionDecision"] if out else None


class GuardTest(unittest.TestCase):
    def test_the_scrat_form_of_creds_ssh(self):
        for command in ('scrat creds ssh acme/prod-ssh -- docker ps',
                        '"C:/x/Scripts/scrat.EXE" --home "C:/n" creds ssh acme/prod-ssh -- uptime'):
            out = decide(command)
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask", command)
            self.assertIn("acme/prod-ssh (scrat creds ssh)", out["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertIsNone(ssh_guard.review("ssh u@203.0.113.10 uptime", {}))      # no hosts: no check

    def test_short_reads_pass(self):
        reads = [
            BOX + "'timeout -k 5 20 docker ps --format \"{{.Names}}\\t{{.Status}}\"'",
            BOX + "'timeout -k 5 20 docker logs --since 30m --tail 500 api-blue 2>&1 | grep -F \"Slow request\" "
                  "| tail -50'",
            BOX + "'timeout 20 df -h / && timeout 20 free -m && timeout 20 uptime'",
            BOX + "'timeout 20 docker inspect --format \"{{.State.StartedAt}}\" app-postgres'",
            BOX + "'timeout 20 journalctl -u docker --since \"30 min ago\" -n 100 --no-pager'",
            BOX + "'timeout 20 systemctl status --no-pager docker'",
            BOX + "'timeout 20 docker stats --no-stream'",
            BOX + "'timeout 20 curl -s -w %{http_code} http://localhost:3000/health'",
            DB + " -c \"SELECT now()\"'",
            DB + "' <<'SQL'\nSELECT id FROM qlskcd_auto_send_order WHERE \"order\"::text LIKE '%update%' LIMIT 5;\n"
                 "SQL",
            "ssh prod 'timeout 20 uptime'",
            "ssh other.example 'sudo reboot'",                       # not a guarded host
            "grep -rn 203.0.113.10 docs",                           # names the box, no SSH call
            "ssh-keygen -F 203.0.113.10",
            "git status --short",
        ]
        for command in reads:
            with self.subTest(command=command):
                self.assertIsNone(decision(command))

    def test_changes_and_long_commands_ask(self):
        asks = [
            BOX + "'sudo docker restart api-blue'",
            BOX + "'timeout 20 docker restart api-blue'",
            BOX + "'timeout 20 docker compose -f /opt/app/docker-compose.prod.yml up -d'",
            BOX + "'timeout 20 docker logs -f api-blue'",
            BOX + "'timeout 20 docker logs api-blue'",               # no --tail or --since
            BOX + "'timeout 20 docker inspect app-postgres'",         # the full output holds the environment
            BOX + "'timeout 20 docker inspect --format \"{{json .Config.Env}}\" api-blue'",
            BOX + "'docker ps'",                                      # no timeout
            BOX + "'timeout 600 docker ps'",                          # over 60 s
            BOX.strip(),                                              # an interactive shell
            "ssh -t ubuntu@203.0.113.10 'timeout 20 uptime'",
            BOX + "'timeout 20 cat /opt/app/acme.env'",
            BOX + "'timeout 20 env'",
            BOX + "'timeout 20 docker ps > /tmp/x'",
            BOX + "'timeout 20 docker ps; rm -rf /tmp/x'",
            BOX + "'timeout 20 echo $(rm x)'",
            BOX + "'timeout 20 docker exec -it api-blue sh'",
            BOX + "'timeout 20 docker exec -i app-postgres psql -U postgres -d app_db -c \"SELECT 1\"'",
            DB + " -c \"SELECT pg_terminate_backend(123)\"'",
            DB + "' <<'SQL'\nUPDATE qlskcd_auto_send_settings SET on = false;\nSQL",
            DB + "' <<'SQL'\nSET default_transaction_read_only = off;\nSELECT 1;\nSQL",
            DB + "' <<'SQL'\n\\copy x TO '/tmp/x.csv'\nSQL",
            "echo 'SELECT 1' | " + DB + "'",                          # the SQL is not visible
            "scp ubuntu@203.0.113.10:/opt/app/docker-compose.prod.yml .",
            "ssh -N -L 5432:localhost:5432 ubuntu@203.0.113.10",
            "ssh -o RemoteCommand=ls ubuntu@203.0.113.10",
            "bash -c \"ssh ubuntu@203.0.113.10 'timeout 20 uptime'\"",   # the guard cannot read the call
            "ssh prod 'timeout 20 docker rm -f x'",                   # an ssh config alias of the box
            "ssh -J ubuntu@203.0.113.10 other.example 'uptime'",
        ]
        for command in asks:
            with self.subTest(command=command):
                self.assertEqual(decision(command), "ask")
        self.assertEqual(decision(BOX + "'timeout 20 docker restart api-blue'", tool="PowerShell"), "ask")

    def test_the_reason_names_the_problems(self):
        reason = decide(BOX + "'docker restart api-blue'")["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("NOT a short read", reason)
        self.assertIn("docker restart is not a read", reason)
        self.assertIn("has no timeout", reason)
        self.assertIn("Read-only by default", reason)

    def test_creds_ssh_always_asks(self):
        read = decide("uv run --script /m/creds.py ssh acme/prod-ssh -- docker ps")
        reason = read["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("Credential use: acme/prod-ssh (scrat creds ssh)", reason)
        self.assertIn("a short read", reason)
        write = decide("uv run --script creds.py ssh acme/prod-ssh -- docker restart api-blue")
        self.assertIn("NOT a short read", write["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertIn("over the 60 s limit", decide("creds.py ssh acme/prod-ssh --timeout 600 -- uptime")
                      ["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertIsNone(decision("uv run --script creds.py ssh acme/other -- docker restart x"))

    def test_a_prior_decision_is_kept(self):
        prior = ssh_guard.ask("Credential use: acme/x. Approve this one run.")
        self.assertIs(decide(BOX + "'timeout 20 uptime'", prior=prior), prior)
        reason = decide(BOX + "'timeout 20 docker restart x'", prior=prior)["hookSpecificOutput"][
            "permissionDecisionReason"]
        self.assertTrue(reason.startswith("Credential use: acme/x.") and "NOT a short read" in reason)
        self.assertIsNone(decision("ls", tool="Read"))

    def test_the_config_table(self):
        cfg = {"ssh_guard": {"hosts": ["198.51.100.9"], "creds": [], "max_seconds": 10}}
        self.assertIsNone(ssh_guard.review(BOX + "'timeout 600 docker restart x'", cfg))
        self.assertIn("timeout 30 s is over the 10 s limit",
                      ssh_guard.review("ssh u@198.51.100.9 'timeout 30 uptime'", cfg)[0])


FAKE_KEY = b"-----BEGIN OPENSSH PRIVATE KEY-----\nfake-key-body-9f3k2\n-----END OPENSSH PRIVATE KEY-----\n"
FAKE_B64 = base64.b64encode(FAKE_KEY).decode()
CATALOG = """# Test catalog

| Name | File | Keys | Tier | Purpose | Used by | Rotate by |
| --- | --- | --- | --- | --- | --- | --- |
| `t/box` | `t.enc.env` | `BOX_SSH_HOST`, `BOX_SSH_USER`, `BOX_SSH_KEY_B64` | agent | Test box | — | — |
| `t/half` | `t.enc.env` | `BOX_SSH_HOST`, `BOX_SSH_USER` | agent | No key | — | — |
| `t/root` | `t.enc.env` | `BOX_SSH_HOST`, `BOX_SSH_USER`, `BOX_SSH_KEY_B64` | owner | Owner only | — | — |
"""
FAKE_AGENT = """import pathlib, signal, sys, time, os
log = open(os.environ["FAKE_LOG"], "a")
sock = sys.argv[sys.argv.index("-a") + 1]
pathlib.Path(sock).write_text("")
log.write("agent-started -D=%s\\n" % ("-D" in sys.argv)); log.flush()
def stop(*_):
    log.write("agent-stopped\\n"); log.flush(); sys.exit(0)
signal.signal(signal.SIGTERM, stop)
while True:
    time.sleep(0.1)
"""
FAKE_ADD = """import hashlib, os, sys
log = open(os.environ["FAKE_LOG"], "a")
if "-L" in sys.argv:
    print("ssh-ed25519 AAAAfake test@box"); sys.exit(0)
data = sys.stdin.buffer.read()
life = sys.argv[sys.argv.index("-t") + 1]
log.write("added %s life=%s sock=%s\\n" % (hashlib.sha256(data).hexdigest(), life, os.environ["SSH_AUTH_SOCK"]))
"""
FAKE_SSH = """import json, os, sys
open(os.environ["FAKE_LOG"], "a").write("ssh " + json.dumps(sys.argv[1:]) + "\\n")
print("value", os.environ["FAKE_PRINT"])
print("stdin=" + sys.stdin.read().strip())
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
"""
TOOLS = shutil.which("sops") and shutil.which("age-keygen")


@unittest.skipUnless(TOOLS and os.name != "nt", "sops and age-keygen on macOS or Linux are needed")
class CredsSshTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.store, self.state, self.temp, self.log = root / "store", root / "state", root / "t", root / "fake.log"
        self.store.mkdir()
        self.temp.mkdir()
        key = root / "key.txt"
        subprocess.run(["age-keygen", "-o", str(key)], check=True, capture_output=True)
        public = subprocess.run(["age-keygen", "-y", str(key)], check=True, capture_output=True, text=True).stdout.strip()
        (self.store / ".sops.yaml").write_text(f"creation_rules:\n  - path_regex: t\\.enc\\.env$\n    age: {public}\n")
        plain = root / "plain.env"
        plain.write_text(f"# Box\nBOX_SSH_HOST=box.test\nBOX_SSH_USER=tester\nBOX_SSH_KEY_B64=\"{FAKE_B64}\"\n")
        with open(self.store / "t.enc.env", "w") as out:
            subprocess.run(["sops", "encrypt", "--filename-override", "t.enc.env", str(plain)], check=True,
                           stdout=out, cwd=self.store)
        plain.unlink()
        (root / "catalog.md").write_text(CATALOG, encoding="utf-8")
        (root / "map.toml").write_text("")
        bin_dir = root / "bin"
        bin_dir.mkdir()
        for name, body in (("ssh-agent", FAKE_AGENT), ("ssh-add", FAKE_ADD), ("ssh", FAKE_SSH)):
            path = bin_dir / name
            path.write_text(f"#!{sys.executable}\n{body}")
            path.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "TMPDIR": str(self.temp),
                    "SCRAT_SECRETS_DIR": str(self.store), "SCRAT_SECRETS_CATALOG": str(root / "catalog.md"),
                    "SCRAT_SECRETS_STATE": str(self.state), "SCRAT_MAP": str(root / "map.toml"),
                    "SCRAT_LOCAL_MAP": str(root / "map.toml"), "FAKE_LOG": str(self.log),
                    "FAKE_PRINT": FAKE_B64, "FAKE_EXIT": "5",
                    "PYTHON_KEYRING_BACKEND": "fake_keyring.FileKeyring", "FAKE_KEYRING_DIR": str(root / "keyring"),
                    "PYTHONPATH": os.pathsep.join(filter(None, [str(Path(__file__).resolve().parent),
                                                                os.environ.get("PYTHONPATH")]))}
        self.env.pop("SCRAT_SECRETS_NO_KEYRING", None)
        (root / "keyring").mkdir()                       # the test key in the test keyring, as key-import puts it
        (root / "keyring" / "scrat-sops--age-key").write_text(
            [line for line in key.read_text().splitlines() if line and not line.startswith("#")][0])

    def tearDown(self):
        self.tmp.cleanup()

    def creds(self, *args, stdin=""):
        out = subprocess.run([sys.executable, "-m", "scrat", "creds", *args], input=stdin,
                             capture_output=True, text=True, env=self.env, timeout=60)
        self.assertNotIn(FAKE_B64, out.stdout + out.stderr)
        self.assertNotIn("fake-key-body", out.stdout + out.stderr)
        return out

    def test_one_wrapped_command_with_the_key_in_the_agent_only(self):
        out = self.creds("ssh", "t/box", "--", "docker", "ps", "--format", "x", stdin="SELECT 1;\n")
        self.assertEqual(out.returncode, 5, out.stderr)
        self.assertIn("value ***", out.stdout)                         # the key value is masked
        self.assertIn("stdin=SELECT 1;", out.stdout)                   # a heredoc reaches the box
        lines = self.log.read_text().splitlines()
        self.assertEqual(lines[0], "agent-started -D=True")
        added = next(line for line in lines if line.startswith("added "))
        self.assertIn(hashlib.sha256(FAKE_KEY).hexdigest(), added)
        self.assertIn("life=50", added)
        args = json.loads(next(line for line in lines if line.startswith("ssh "))[4:])
        for option in ("BatchMode=yes", "StrictHostKeyChecking=yes", "IdentitiesOnly=yes", "ConnectTimeout=10"):
            self.assertIn(option, args)
        self.assertEqual(args[:2], ["-F", "none"])
        self.assertTrue(args[args.index("-i") + 1].endswith("key.pub"))
        self.assertEqual(args[-2:], ["tester@box.test", "timeout -k 5 20 sh -c 'docker ps --format x'"])
        self.assertEqual(lines[-1], "agent-stopped")
        self.assertEqual(list(self.temp.iterdir()), [])                 # the folder and its socket are gone
        row = json.loads(next(self.state.glob("use-*.jsonl")).read_text().splitlines()[-1])
        self.assertEqual((row["names"], row["command"], row["exit"]), (["t/box"], "ssh", 5))

    def test_the_timeout_option_and_the_usage(self):
        self.env["FAKE_EXIT"] = "0"
        out = self.creds("ssh", "t/box", "--timeout", "7", "--", "uptime")
        self.assertEqual(out.returncode, 0, out.stderr)
        args = json.loads(next(l for l in self.log.read_text().splitlines() if l.startswith("ssh "))[4:])
        self.assertEqual(args[-1], "timeout -k 5 7 sh -c uptime")
        for bad in (["--timeout", "61", "--", "uptime"], ["uptime"], ["--timeout=x", "--", "uptime"]):
            with self.subTest(args=bad):
                self.assertEqual(self.creds("ssh", "t/box", *bad).returncode, 2)

    def test_the_tier_and_the_three_keys(self):
        out = self.creds("ssh", "t/root", "--", "uptime")
        self.assertEqual(out.returncode, 2)
        self.assertIn("Only the owner", out.stderr)
        out = self.creds("ssh", "t/half", "--", "uptime")
        self.assertEqual(out.returncode, 2)
        self.assertIn("ends with _SSH_KEY_B64", out.stderr)
        self.assertFalse(self.log.exists())

    def test_a_dotenv_value_in_quotes(self):
        for raw, want in (('"abc"', "abc"), ("'abc'", "abc"), (" abc ", "abc"), ('"abc', '"abc'),
                          ("'abc\"", "'abc\""), ('"', '"'), ("", "")):
            with self.subTest(raw=raw):
                self.assertEqual(creds_ssh.unquote(raw), want)


if __name__ == "__main__":
    unittest.main(verbosity=1)
