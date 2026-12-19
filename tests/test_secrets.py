"""Tests of creds.py and the PreToolUse guard, with a temp age key, a temp SOPS file and a fake value.
They never touch the real store or the OS credential store. Needs sops and age-keygen on the PATH; the
creds.py tests are skipped without them. Run with `uv run --script hooks/test_creds.py`."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
FAKE = "fake-Value-9f3k2"            # the test value; it must never appear in any output
CATALOG = """# Test catalog

| Name | File | Keys | Tier | Purpose | Used by | Rotate by |
| --- | --- | --- | --- | --- | --- | --- |
| `t/app` | `t.enc.env` | `APP_USER`, `APP_PASS` | agent | Test app login | — | 2020-01-01 |
| `t/root` | `t.enc.env` | `ROOT_PASS` | owner | Owner only | — | — |
"""
TOOLS = shutil.which("sops") and shutil.which("age-keygen")
CFG = {"secrets": {"protect": ["team-creds.txt", "team-creds.env", "vault.txt", "*-vault.txt",
                               "*/sops/age/keys.txt"]}}


@unittest.skipUnless(TOOLS, "sops and age-keygen are needed")
class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.store, self.state = root / "store", root / "state"
        self.store.mkdir()
        key = root / "key.txt"
        subprocess.run(["age-keygen", "-o", str(key)], check=True, capture_output=True)
        public = subprocess.run(["age-keygen", "-y", str(key)], check=True, capture_output=True, text=True).stdout.strip()
        (self.store / ".sops.yaml").write_text(f"creation_rules:\n  - path_regex: t\\.enc\\.env$\n    age: {public}\n")
        plain = root / "plain.env"
        plain.write_text(f"# Test app\nAPP_USER=tester\nAPP_PASS={FAKE}\nROOT_PASS=root-{FAKE}\n")
        with open(self.store / "t.enc.env", "w") as out:
            subprocess.run(["sops", "encrypt", "--filename-override", "t.enc.env", str(plain)], check=True,
                           stdout=out, cwd=self.store)
        plain.unlink()
        (root / "catalog.md").write_text(CATALOG, encoding="utf-8")
        (root / "map.toml").write_text("")
        self.key = key
        self.env = {**os.environ, "SCRAT_SECRETS_DIR": str(self.store), "SCRAT_SECRETS_CATALOG": str(root / "catalog.md"),
                    "SCRAT_SECRETS_STATE": str(self.state), "SCRAT_MAP": str(root / "map.toml"),
                    "SCRAT_LOCAL_MAP": str(root / "map.toml"), "PYTHON_KEYRING_BACKEND": "fake_keyring.FileKeyring",
                    "PYTHONPATH": os.pathsep.join(filter(None, [str(HERE), os.environ.get("PYTHONPATH")])),
                    "FAKE_KEYRING_DIR": str(root / "keyring")}
        self.env.pop("SCRAT_SECRETS_NO_KEYRING", None)
        self.store_key(key)

    def store_key(self, path=None, text=None):
        """Put the secret line of a key file (or text) into the test keyring; None takes the entry out."""
        entry = Path(self.env["FAKE_KEYRING_DIR"]) / "scrat-sops--age-key"
        if path is None and text is None:
            entry.unlink(missing_ok=True)
            return
        entry.parent.mkdir(exist_ok=True)
        if path is not None:
            text = [line for line in path.read_text().splitlines() if line and not line.startswith("#")][0]
        entry.write_text(text)

    def tearDown(self):
        self.tmp.cleanup()

    def secrets(self, *args):
        out = subprocess.run([sys.executable, "-m", "scrat", "creds", *args], capture_output=True, text=True, env=self.env,
                             timeout=60)
        self.assertNotIn(FAKE, out.stdout + out.stderr)
        return out

    def test_run_gives_the_value_to_the_child_and_masks_it(self):
        code = "import os,sys; print('user', os.environ['APP_USER']); print(os.environ['APP_PASS']); " \
               "print(len(os.environ['APP_PASS']), file=sys.stderr); sys.exit(3)"
        out = self.secrets("run", "t/app", "--", sys.executable, "-c", code)
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertIn("user ***", out.stdout)              # every value of 4 or more characters is masked
        self.assertIn("***", out.stdout)
        self.assertIn(str(len(FAKE)), out.stderr)
        log = next(self.state.glob("use-*.jsonl")).read_text()
        row = json.loads(log.splitlines()[-1])
        self.assertEqual((row["names"], row["exit"]), (["t/app"], 3))
        self.assertNotIn(FAKE, log)

    def test_run_gives_only_the_named_keys(self):
        out = self.secrets("run", "t/app", "--", sys.executable, "-c",
                           "import os; print('ROOT_PASS' in os.environ, any(k.startswith('SOPS_AGE') for k in os.environ))")
        self.assertEqual(out.stdout.strip(), "False False")

    def test_run_refuses_owner_tier_and_unknown_names(self):
        out = self.secrets("run", "t/root", "--", sys.executable, "-c", "print(1)")
        self.assertEqual(out.returncode, 2)
        self.assertIn("Only the owner", out.stderr)
        out = self.secrets("run", "t/none", "--", sys.executable, "-c", "print(1)")
        self.assertEqual(out.returncode, 2)
        self.assertIn("not in the catalog", out.stderr)
        self.assertFalse(self.state.exists())

    def test_run_needs_the_separator(self):
        self.assertEqual(self.secrets("run", "t/app", sys.executable).returncode, 2)

    def test_run_today_and_the_grants_command(self):
        out = self.secrets("run", "--today", "t/app", "--", sys.executable, "-c",
                           "import os; print(len(os.environ['APP_PASS']))")
        self.assertEqual((out.returncode, out.stdout.strip()), (0, str(len(FAKE))), out.stderr)
        self.assertEqual(self.secrets("run", "--today", "--", sys.executable).returncode, 2)
        self.assertIn("0 day grants", self.secrets("grants").stdout)
        self.assertIn("Ended 0 day grants", self.secrets("grants", "--revoke").stdout)

    def test_check_and_list(self):
        out = self.secrets("check", "--decrypt")
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("Decrypted t.enc.env: 3 keys", out.stdout)
        self.assertIn("t/app: rotate by 2020-01-01 has passed", out.stdout)
        self.assertIn("t/app", self.secrets("list").stdout)
        catalog = Path(self.env["SCRAT_SECRETS_CATALOG"])
        catalog.write_text(CATALOG.replace("`APP_PASS`", "`APP_PASS`, `APP_TOKEN`"), encoding="utf-8")
        out = self.secrets("check")
        self.assertEqual(out.returncode, 1)
        self.assertIn("not in t.enc.env: APP_TOKEN", out.stdout)

    def test_sops_reads_the_key_from_a_command(self):
        from scrat import sops_key
        helper = Path(self.tmp.name) / "key dir" / "print key.py"           # spaces test the quoting
        helper.parent.mkdir()
        helper.write_text(f"print(open({str(self.key)!r}).read().strip().splitlines()[-1])\n")
        env = dict(self.env)
        env[sops_key.VARIABLE] = f"{sops_key.quote(sys.executable)} {sops_key.quote(helper)}"
        out = subprocess.run(["sops", "decrypt", str(self.store / "t.enc.env")], env=env, capture_output=True,
                             text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr[-300:])
        self.assertIn("APP_USER=tester", out.stdout)

    def test_key_cmd_refuses_agents_and_a_missing_key(self):
        self.store_key()                                                     # key-cmd never prints the test key
        agent = self.secrets("key-cmd")                                      # this test runs in a session or not
        self.env["CLAUDECODE"] = "1"
        out = self.secrets("key-cmd")
        self.assertEqual((out.returncode, out.stdout), (1, ""))
        self.assertIn("agent session", out.stderr)
        self.env.pop("CLAUDECODE")
        out = self.secrets("key-cmd")
        self.assertEqual((out.returncode, out.stdout), (1, ""))
        self.assertIn("no age key", out.stderr)
        self.assertEqual(agent.stdout, "")

    def test_the_key_comes_from_the_os_store_only(self):
        out = self.secrets("check", "--decrypt")
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("Age key on this device: OS credential store (service scrat-sops)", out.stdout)
        self.store_key()
        self.env["SOPS_AGE_KEY_FILE"] = str(self.key)                       # a good key file: never used
        for text in (None, "   ", "not a key"):
            if text is not None:
                self.store_key(text=text)
            out = self.secrets("run", "t/app", "--", sys.executable, "-c", "print(1)")
            self.assertEqual((out.returncode, out.stdout), (2, ""), text)
            self.assertIn("key-import --file PATH", out.stderr)
            self.assertIn("no age key" if text != "not a key" else "is not an age key", out.stderr)
        out = self.secrets("check")
        self.assertEqual(out.returncode, 1)
        self.assertIn("Age key on this device: none", out.stdout)
        self.assertIn("Problem: the entry of service scrat-sops", out.stdout)

    def test_a_wrong_key_fails_without_a_value(self):
        other = Path(self.tmp.name) / "other.txt"
        subprocess.run(["age-keygen", "-o", str(other)], check=True, capture_output=True)
        self.store_key(other)
        out = self.secrets("run", "t/app", "--", sys.executable, "-c", "print(1)")
        self.assertEqual(out.returncode, 2)
        self.assertIn("could not decrypt t.enc.env", out.stderr)
        self.assertIn("key-import --file PATH", out.stderr)


class LayoutTest(unittest.TestCase):
    """The store in the home, the default names, old config keys and the templates; no sops needed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.catalog, self.map = root / "catalog.md", root / "map.toml"
        self.catalog.write_text(CATALOG.split("| `t/app`")[0], encoding="utf-8")   # the header, no rows
        self.map.write_text("")
        self.env = {**os.environ, "SCRAT_SECRETS_DIR": str(root / "home" / "secrets"),
                    "SCRAT_SECRETS_CATALOG": str(self.catalog), "SCRAT_SECRETS_STATE": str(root / "state"),
                    "SCRAT_SECRETS_NO_KEYRING": "1", "SCRAT_MAP": str(self.map), "SCRAT_LOCAL_MAP": str(self.map)}
        self.env.pop("SCRAT_CREDS_DIR", None)

    def tearDown(self):
        self.tmp.cleanup()

    def secrets(self, *args):
        return subprocess.run([sys.executable, "-m", "scrat", "creds", *args], capture_output=True, text=True,
                              env=self.env, timeout=60)

    def test_a_new_home_has_no_store_and_no_problem(self):
        out = self.secrets("check")
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("Note: no credentials yet", out.stdout)
        self.assertIn("Creds checkout: not on this device", out.stdout)
        self.assertIn("no credentials yet", self.secrets("list").stdout)
        self.catalog.write_text(CATALOG, encoding="utf-8")                    # rows, but no store: a problem
        out = self.secrets("check")
        self.assertEqual(out.returncode, 1)
        self.assertIn("Problem: no credentials yet", out.stdout)

    def test_a_new_home_has_no_catalog_and_no_problem(self):
        self.catalog.unlink()
        out = self.secrets("list")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("Note: no catalog note at", out.stdout)
        self.assertIn("scrat creds add makes it", out.stdout)
        self.assertIn("Note: no credentials yet", out.stdout)
        out = self.secrets("check")
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("Note: no catalog note at", out.stdout)
        Path(self.env["SCRAT_SECRETS_DIR"]).mkdir(parents=True)              # a store with no catalog: a problem
        out = self.secrets("check")
        self.assertEqual(out.returncode, 1)
        self.assertIn("Problem: no catalog note at", out.stdout)
        out = self.secrets("run", "t/app", "--", sys.executable, "-c", "print(1)")
        self.assertEqual(out.returncode, 2)
        self.assertIn("no catalog note at", out.stderr)

    def test_old_config_keys_are_problems(self):
        self.map.write_text('[secrets]\nsource = "org/keys/plain.env"\nsource_repo = "org/keys"\n', encoding="utf-8")
        out = self.secrets("check")
        self.assertEqual(out.returncode, 1)
        self.assertIn("[secrets] source_repo: remove it", out.stdout)
        self.assertIn("[secrets] source: a file name in the creds checkout now", out.stdout)

    def test_the_default_names_and_the_store_in_the_home(self):
        from unittest import mock
        from scrat import creds, repo_map
        with mock.patch.object(creds, "settings", return_value={"target": "x.enc.env"}), \
                mock.patch.dict(os.environ, {"SCRAT_SECRETS_DIR": ""}):
            self.assertEqual(creds.option("target"), "x.enc.env")
            self.assertEqual(creds.option("store"), "secrets")
            self.assertEqual(creds.paths()[0], repo_map.ROOT / "secrets")

    def test_key_import_needs_a_key_file(self):
        out = self.secrets("key-import")
        self.assertEqual(out.returncode, 2)
        self.assertIn("--file", out.stderr)

    def test_the_workflow_templates(self):
        encrypt = self.secrets("workflow").stdout
        self.assertIn("name: Encrypt agent creds", encrypt)
        self.assertIn("secrets.PRIV_ACCESS_PRIVATE_KEY", encrypt)
        self.assertIn("permission-contents: write", encrypt)
        self.assertIn("name: Check secrets", self.secrets("workflow", "check").stdout)


class GuardTest(unittest.TestCase):
    def setUp(self):
        from scrat import secret_guard
        self.guard = secret_guard

    def decision(self, tool, **given):
        out = self.guard.decide({"tool_name": tool, "tool_input": given, "cwd": str(HERE)}, CFG)
        return (out or {}).get("hookSpecificOutput", {}).get("permissionDecision")

    def test_shell_commands(self):
        cases = {
            "sops decrypt acme.enc.env": "deny",
            "SOPS_AGE_KEY_FILE=k.txt sops -d acme.enc.env": "deny",
            "C:/bin/sops.exe exec-env acme.enc.env 'env'": "deny",
            "sops edit acme.enc.env": "deny",
            "sops encrypt --filename-override acme.enc.env plain.env": None,
            "sops --version": None,
            "cat .sops.yaml && git add .sops.yaml": None,
            "age -d -i key.txt file.age": "deny",
            "cat D:/working/acme/key-vault/vault.txt": "deny",
            "type D:\\working\\acme\\key-vault\\team-creds.env": "deny",
            "Get-Content ./acme-web-vault.txt": "deny",
            "cat ~/.config/sops/age/keys.txt": "deny",
            "python -c \"import keyring; keyring.get_password('scrat-sops', 'age-key')\"": "deny",
            "uv run --script creds.py key-import --file x.txt": "deny",
            "uv run --script D:/m/creds.py run acme/grafana -- curl -s x": "ask",
            "uv run --script creds.py check": None,
            "git status --short": None,
            "git -C D:/w/key-vault add team-creds.env .github/workflows/x.yml": None,
            "git show HEAD:team-creds.env": "deny",
            "git add team-creds.env && cat team-creds.env": "deny",
            "git commit -m 'x' team-creds.env | tee log": "deny",
            "uv run --script D:/m/creds.py add": "deny",
            "uv run --script D:/m/creds.py key-cmd": "deny",
            "uv run --script D:/m/creds.py key-setup": "ask",
            "uv run --script creds.py key-setup && sops -d x.enc.env": "deny",
            "scrat creds run acme/grafana -- curl -s x": "ask",
            '"C:/x/Scripts/scrat.EXE" --home "C:/n" creds run acme/grafana -- curl x': "ask",
            "scrat --home /n creds add": "deny",
            "scrat creds key-cmd": "deny",
            "scrat creds key-setup": "ask",
        }
        for command, want in cases.items():
            with self.subTest(command=command):
                self.assertEqual(self.decision("Bash", command=command), want)
        self.assertEqual(self.decision("PowerShell", command="sops -d x.enc.env"), "deny")

    def test_read_and_grep(self):
        self.assertEqual(self.decision("Read", file_path="D:/working/acme/key-vault/team-creds.txt"), "deny")
        self.assertEqual(self.decision("Read", file_path="D:/working/example-owner/acme-secrets/.sops.yaml"), None)
        self.assertEqual(self.decision("Grep", pattern="x", path="C:/x/sops/age/keys.txt"), "deny")
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "vault.txt").write_text("x")
            self.assertEqual(self.decision("Grep", pattern="AGE", path=folder), "deny")
        self.assertEqual(self.decision("Grep", pattern="x", path=str(HERE)), None)
        self.assertEqual(self.decision("Write", file_path="D:/w/key-vault/team-creds.env", content="A=1"), "deny")
        self.assertEqual(self.decision("Edit", file_path=str(HERE / "secret_guard.py")), None)


class GrantTest(unittest.TestCase):
    """Day grants: the guard prompt, the PostToolUse confirm, the end of the day and revoke (a temp state folder)."""
    PLAIN = "uv run --script D:/m/creds.py run acme/grafana -- curl -s y"

    def setUp(self):
        from scrat import creds_grants
        from scrat import secret_guard
        self.grants, self.guard = creds_grants, secret_guard
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("SCRAT_SECRETS_STATE")
        os.environ["SCRAT_SECRETS_STATE"] = self.tmp.name
        self.calls = 0

    def tearDown(self):
        if self.old is None:
            os.environ.pop("SCRAT_SECRETS_STATE", None)
        else:
            os.environ["SCRAT_SECRETS_STATE"] = self.old
        self.tmp.cleanup()

    def pre(self, command, session="s1", tool="Bash"):
        """(the hook input, the kind of guard output: deny, ask, notice or None, the output)."""
        self.calls += 1
        data = {"tool_name": tool, "tool_input": {"command": command}, "session_id": session,
                "tool_use_id": f"toolu_{self.calls}", "cwd": str(HERE)}
        out = self.guard.decide(data, CFG)
        kind = (out or {}).get("hookSpecificOutput", {}).get("permissionDecision")
        return data, kind or ("notice" if out and "systemMessage" in out else None), out

    def grant(self, names="acme/grafana", session="s1"):
        data, kind, _ = self.pre(f"uv run --script D:/m/creds.py run --today {names} -- curl -s x", session)
        self.assertEqual(kind, "ask")
        return self.grants.confirm(data)

    def test_a_day_grant_needs_the_approved_run(self):
        data, kind, out = self.pre("uv run --script D:/m/creds.py run --today acme/grafana,acme/ubq -- curl -s x")
        self.assertEqual(kind, "ask")
        self.assertIn("until 23:59 today", out["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertEqual(self.pre(self.PLAIN)[1], "ask")                     # not approved yet: no grant
        self.assertEqual(self.grants.confirm({**data, "tool_use_id": "toolu_other"}), [])
        self.assertEqual(self.grants.confirm({**data, "session_id": "s2"}), [])
        self.assertEqual(self.grants.confirm(data), ["acme/grafana", "acme/ubq"])     # PostToolUse: it ran
        self.assertEqual(self.grants.confirm(data), [])                      # a mark works once
        _, kind, out = self.pre(self.PLAIN)
        self.assertEqual(kind, "notice")
        self.assertIn("acme/grafana", out["systemMessage"])
        self.assertEqual(self.pre(self.PLAIN, tool="PowerShell")[1], "notice")
        self.assertEqual(self.pre(self.PLAIN, session="s2")[1], "ask")       # another session
        self.assertEqual(self.pre(self.PLAIN + " && uv run --script D:/m/creds.py run acme/netlify -- x")[1], "ask")
        self.assertEqual(self.pre(self.PLAIN + "; uv run --script D:/m/creds.py key-setup")[1], "ask")
        self.assertEqual(self.pre("sops -d x.enc.env; " + self.PLAIN)[1], "deny")
        self.assertEqual(self.pre("uv run --script D:/m/creds.py run --help")[1], "ask")
        events = [json.loads(line)["event"] for path in Path(self.tmp.name).glob("grants-*.jsonl")
                  for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(events, ["asked", "granted", "used", "used"])

    def test_a_denied_prompt_leaves_no_grant(self):
        self.pre("uv run --script D:/m/creds.py run --today acme/grafana -- curl -s x")
        # The owner denies: Claude Code runs no PostToolUse hook, so nothing confirms the mark.
        self.assertEqual(self.pre(self.PLAIN)[1], "ask")
        self.assertEqual(self.grants.active(), [])

    def test_the_grant_ends_at_midnight_and_on_revoke(self):
        from datetime import timedelta
        self.assertEqual(self.grant(), ["acme/grafana"])
        session = self.grants.session_key("s1")
        now = self.grants.now_here()
        self.assertEqual(self.grants.granted(session, now), {"acme/grafana"})
        self.assertEqual(self.grants.granted(session, self.grants.end_of_day(now) + timedelta(seconds=1)), set())
        self.assertEqual(self.grants.revoke(["acme/ubq"]), [])
        self.assertEqual(len(self.grants.revoke([])), 1)
        self.assertEqual(self.pre(self.PLAIN)[1], "ask")

    def test_a_broken_file_gives_no_grant(self):
        path = Path(self.tmp.name) / self.grants.FILE
        path.write_text("not json", encoding="utf-8")
        self.assertEqual(self.pre(self.PLAIN)[1], "ask")
        row = {"name": "acme/grafana", "session": self.grants.session_key("s1"), "until": "2099-01-01T00:00:00"}
        path.write_text(json.dumps({"grants": [row]}), encoding="utf-8")     # no time zone: not valid
        self.assertEqual(self.pre(self.PLAIN)[1], "ask")

    def test_the_grants_files_are_protected(self):
        path = str(Path(self.tmp.name) / self.grants.FILE)
        cases = [("Read", {"file_path": path}), ("Write", {"file_path": path, "content": "{}"}),
                 ("Edit", {"file_path": path + ".tmp"}), ("Bash", {"command": f"echo x > {path}"}),
                 ("PowerShell", {"command": "Set-Content ~/.claude/state/secrets/creds-grants.json x"})]
        for tool, given in cases:
            with self.subTest(tool=tool, given=given):
                out = self.guard.decide({"tool_name": tool, "tool_input": given, "cwd": str(HERE)}, CFG)
                self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")


class AddTest(unittest.TestCase):
    """creds.py add: the file writes, the checks and the refusal without a terminal."""
    def setUp(self):
        from scrat import creds_add
        self.add = creds_add
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.source, self.catalog = root / "team-creds.env", root / "catalog.md"
        self.source.write_text("# Old\nOLD_USER=someone\n", encoding="utf-8")
        self.catalog.write_text(CATALOG + "\n## Relations\n", encoding="utf-8")
        self.map = root / "scrat.toml"
        self.map.write_text('[secrets]\ntarget = "t.enc.env"\n', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_append_and_catalog_row(self):
        pairs = [("GRAFANA_PROD_URL", "http://h:3000"), ("GRAFANA_PROD_PASS", FAKE)]
        self.assertEqual(self.add.key_prefix("Grafana prod (LAN)"), "GRAFANA_PROD_LAN")
        self.assertEqual(self.add.check_entry(self.source, "Grafana prod", pairs), [])
        self.add.append_entry(self.source, "Grafana prod", pairs)
        self.assertEqual(self.source.read_text(encoding="utf-8"),
                         f"# Old\nOLD_USER=someone\n\n# Grafana prod\nGRAFANA_PROD_URL=http://h:3000\nGRAFANA_PROD_PASS={FAKE}\n")
        row = self.add.catalog_row("t/grafana", "t.enc.env", [k for k, _ in pairs], "agent", "Login | web", "")
        self.add.add_catalog_row(self.catalog, row)
        text = self.catalog.read_text(encoding="utf-8")
        self.assertIn("| `t/grafana` | `t.enc.env` | `GRAFANA_PROD_URL`, `GRAFANA_PROD_PASS` | agent | Login / web | — | — |", text)
        self.assertLess(text.index("t/root"), text.index("t/grafana"))
        self.assertLess(text.index("t/grafana"), text.index("## Relations"))
        self.assertNotIn(FAKE, text)

    def test_the_first_row_makes_the_catalog_note(self):
        new = Path(self.tmp.name) / "knowledge" / "secrets" / "catalog.md"
        self.add.add_catalog_row(new, self.add.catalog_row("t/one", "t.enc.env", ["ONE_PASS"], "agent", "One", ""))
        text = new.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\ntitle: Credentials catalog\n"))
        self.assertTrue(text.endswith("| --- | --- | --- | --- | --- | --- | --- |\n| `t/one` | `t.enc.env` | `ONE_PASS` | agent | One | — | — |\n"))
        from scrat import creds
        entries, problems = creds.load_catalog(new)
        self.assertEqual(([e.name for e in entries], problems), (["t/one"], []))

    def test_check_entry_refuses_bad_lines(self):
        problems = self.add.check_entry(self.source, "x", [("OLD_USER", "a"), ("bad key", "b"), ("NEW", ""),
                                                           ("SPACE", " v"), ("TWICE", "1"), ("TWICE", "2")])
        self.assertEqual(len(problems), 5, problems)

    def test_the_terminal_flow(self):
        from unittest import mock
        import io

        class Tty(io.StringIO):
            def isatty(self):
                return True
        answers = ["Grafana prod", "", "http://h:3000", "admin", "api token", "", "t/grafana-prod", "", "Grafana login",
                   "", "y", "n"]
        hidden = [FAKE, FAKE, "tok-123456"]
        screen = Tty()
        with mock.patch("sys.stdin", Tty()), mock.patch("sys.stdout", screen), \
                mock.patch("builtins.input", side_effect=answers), mock.patch("getpass.getpass", side_effect=hidden):
            self.add.add(self.source, "t.enc.env", self.catalog, {"t/app"}, {"repo": "o/r", "workflow": "w.yml"})
        self.assertNotIn(FAKE, screen.getvalue())
        self.assertIn(f"GRAFANA_PROD_PASS=<{len(FAKE)} characters>", screen.getvalue())
        self.assertTrue(self.source.read_text(encoding="utf-8").endswith(
            f"# Grafana prod\nGRAFANA_PROD_URL=http://h:3000\nGRAFANA_PROD_USER=admin\nGRAFANA_PROD_PASS={FAKE}\n"
            "GRAFANA_PROD_API_TOKEN=tok-123456\n"))
        self.assertIn("| `t/grafana-prod` | `t.enc.env` | `GRAFANA_PROD_URL`, `GRAFANA_PROD_USER`, `GRAFANA_PROD_PASS`, "
                      "`GRAFANA_PROD_API_TOKEN` | agent | Grafana login | — | — |", self.catalog.read_text(encoding="utf-8"))

    def test_add_needs_a_terminal(self):
        out = subprocess.run([sys.executable, "-m", "scrat", "creds", "add"], stdin=subprocess.DEVNULL, capture_output=True,
                             text=True, timeout=60, env={**os.environ, "SCRAT_SECRETS_SOURCE": str(self.source), "SCRAT_MAP": str(self.map),
                                                         "SCRAT_SECRETS_CATALOG": str(self.catalog)})
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("terminal", out.stderr)
        self.assertEqual(self.source.read_text(encoding="utf-8"), "# Old\nOLD_USER=someone\n")


if __name__ == "__main__":
    unittest.main(verbosity=1)
