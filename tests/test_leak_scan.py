"""Tests of scrat leak-scan: the word list from the config and the scan of a git repo. Temp git repos with the made-up
org `acme` only."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scrat import leak_scan as kit_scan

CFG = {
    "orgs": {"acme": {}, "personal": {}},
    "groups": {"acmegroup": "acme", "samples": "skip"},
    "remotes": {"github.com/acme-corp": "acme", "bitbucket.org": "skip"},
    "docs": {"acme-portal-docs": "acme/acme-portal/docs", "agent-memory": "x/agent-memory"},
    "worklog": {"repo": "example-owner/worklog"},
    "secrets": {"repo": "example-owner/acme-secrets", "source": "acme/keys/creds.env", "protect": ["acme_id_rsa", "*.pem"]},
    "ssh_guard": {"hosts": ["192.0.2.7", "acme-prod1"], "creds": ["acme/prod-ssh"]},
    "judge": {"credential": "acme/claude-key"},
    "kit_scan": {"words": ["Wile E"], "generic": ["keys"], "allow": ["github.com/example-owner/scrat"]},
}
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=ENV)


class WordsTest(unittest.TestCase):
    def test_words_come_from_the_config(self):
        found = kit_scan.words(CFG, devices=["laptop9"], home="jdoe", email="jdoe@example.org")
        for word in ("acme", "acmegroup", "acme-corp", "acme-portal", "example-owner", "acme-secrets", "creds.env",
                     "acme_id_rsa", "192.0.2.7", "acme-prod1", "acme/prod-ssh", "prod-ssh", "acme/claude-key",
                     "laptop9", "jdoe", "jdoe@example.org", "wile e"):
            self.assertIn(word, found)
        for word in ("personal", "samples", "skip", "worklog", "agent-memory", "keys", "*.pem", "bitbucket.org"):
            self.assertNotIn(word, found)

    def test_longest_word_first(self):
        found = kit_scan.words(CFG)
        self.assertLess(found.index("acme-portal"), found.index("acme"))


class ScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kit = Path(self.tmp.name)
        git(self.kit, "init", "-q", "-b", "main")
        self.words = kit_scan.words(CFG)
        self.allow = CFG["kit_scan"]["allow"]

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, name, text, message="add"):
        (self.kit / name).write_text(text, encoding="utf-8")
        git(self.kit, "add", "-A")
        git(self.kit, "commit", "-q", "-m", message)

    def test_clean_kit(self):
        self.commit("README.md", "Install: uv tool install git+https://github.com/example-owner/scrat@v0.1.0\n")
        found, emails = kit_scan.scan(self.kit, self.words, self.allow)
        self.assertEqual(found, [])
        self.assertEqual(emails, ["t@example.com"])

    def test_finds_words_in_files_and_new_files(self):
        self.commit("a.py", "HOSTS = ['acme-prod1']\nx = 'acmex'\n")
        (self.kit / "new.txt").write_text("ssh 192.0.2.7\n", encoding="utf-8")
        found, _ = kit_scan.scan(self.kit, self.words, self.allow)
        self.assertCountEqual(found, ["a.py:1: acme-prod1", "new.txt:1: 192.0.2.7"])   # acmex is another word

    def test_finds_a_deleted_file_in_the_history(self):
        self.commit("old.txt", "owner example-owner\n")
        (self.kit / "old.txt").unlink()
        git(self.kit, "commit", "-q", "-am", "remove")
        found, _ = kit_scan.scan(self.kit, self.words, self.allow)
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].startswith("history old.txt@"))
        self.assertTrue(found[0].endswith(": example-owner"))

    def test_finds_commit_messages_refs_and_paths(self):
        self.commit("ok.txt", "nothing\n", message="Move the acme hooks")
        git(self.kit, "branch", "acme-fix")
        (self.kit / "acme_id_rsa").write_text("x\n", encoding="utf-8")
        found, _ = kit_scan.scan(self.kit, self.words, self.allow)
        self.assertIn("path:1: acme_id_rsa", found)
        self.assertTrue(any(f.endswith("message:1: acme") for f in found))
        self.assertIn("ref:1: acme", found)                # the branch acme-fix

    def test_empty_repo(self):
        self.assertEqual(kit_scan.scan(self.kit, self.words, self.allow), ([], []))

    def test_install_hook(self):
        which = lambda name: "/opt/bin/scrat"                                               # noqa: E731
        hook = kit_scan.install_hook(self.kit, "/notes", which)
        text = hook.read_text(encoding="utf-8")
        self.assertIn(kit_scan.HOOK_MARK, text)
        self.assertIn('"/opt/bin/scrat" --home "/notes" leak-scan "$root"', text)
        self.assertIn("gitleaks git --no-banner --redact", text)
        if os.name != "nt":
            self.assertTrue(os.access(hook, os.X_OK))
        self.assertEqual(kit_scan.install_hook(self.kit, "/notes", which), hook)            # ours: replaced
        hook.write_text("#!/bin/sh\n# scrat pre-push, written by agent-memory manage.py kit-scan --install-hook\n",
                        encoding="utf-8")
        self.assertEqual(kit_scan.install_hook(self.kit, "/notes", which), hook)            # the older hook too
        hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        with self.assertRaises(SystemExit):
            kit_scan.install_hook(self.kit, "/notes", which)                                # not ours: refused

    def test_run_reads_the_leak_scan_table_and_the_older_name(self):
        self.commit("a.txt", "Wile E was here\n")
        cfg = {**CFG, "leak_scan": CFG["kit_scan"]}
        del cfg["kit_scan"]
        report, code = kit_scan.run(self.kit, cfg, self.kit)
        self.assertEqual(code, 1)
        self.assertIn("a.txt:1: Wile E", report)
        self.assertIn("leak-scan: 1 finding(s)", report)
        self.assertEqual(kit_scan.run(self.kit, CFG, self.kit)[1], 1)                      # [kit_scan] still counts

if __name__ == "__main__":
    unittest.main()
