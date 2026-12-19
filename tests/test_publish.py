"""Tests of scrat publish (the private-origin rule, the upstream check, only notes, logs and eval results) and of
scrat judge setup (the [judge] table, the test call, the next steps). Temp git repos with a local bare remote and a
fake gh answer: no network, no model."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scrat import judge_channel
from scrat import judge_setup
from scrat import publish

GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout.strip()


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


class PublishTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.remote, self.home = base / "remote.git", base / "notes"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True, env=GIT_ENV)
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.home)], check=True, env=GIT_ENV,
                       capture_output=True)
        write(self.home / "knowledge" / "acme" / "box.md", "# Box\n")
        write(self.home / "scrat.toml", "[orgs.acme]\n")
        git(self.home, "add", "-A")
        git(self.home, "commit", "-q", "-m", "first")
        git(self.home, "push", "-q", "-u", "origin", "main")
        self.private = True

    def tearDown(self):
        self.tmp.cleanup()

    def runner(self, args, **kwargs):
        """subprocess.run with a fake `gh repo view` and the test git identity."""
        if args[0] == "gh":
            body = json.dumps({"url": str(self.remote), "isPrivate": self.private})
            return subprocess.CompletedProcess(args, 0, body, "")
        return subprocess.run(args, env=GIT_ENV, **kwargs)

    def test_publishes_only_notes_logs_and_results(self):
        write(self.home / "knowledge" / "acme" / "box.md", "# Box\n\nPort 22.\n")
        write(self.home / "knowledge" / "acme" / "new note.md", "# New\n")          # a space in the name
        write(self.home / "logs" / "recall" / "dev1" / "2026-12.jsonl", "{}\n")
        write(self.home / "eval" / "results.md", "| row |\n")
        write(self.home / "scrat.toml", "[orgs.acme]\ncalendar = \"x\"\n")          # not a note: stays
        preview = publish.run(self.home, dry_run=True, runner=self.runner)
        self.assertIn("Would publish 4 files", preview[0])
        self.assertIn("  knowledge/acme/new note.md", preview)
        self.assertNotIn("  scrat.toml", preview)
        self.assertEqual(git(self.home, "rev-list", "--count", "HEAD"), "1")          # a dry run commits nothing
        report = publish.run(self.home, runner=self.runner)
        self.assertEqual(report[-1], "Committed and pushed.")
        self.assertEqual(git(self.remote, "rev-list", "--count", "main"), "2")
        self.assertEqual(git(self.home, "status", "--porcelain"), "M scrat.toml")
        self.assertIn("Nothing to publish", publish.run(self.home, runner=self.runner)[0])

    def test_a_home_with_no_origin_has_nothing_to_publish(self):
        git(self.home, "remote", "remove", "origin")
        with self.assertRaises(SystemExit) as stop:
            publish.run(self.home, runner=self.runner)
        self.assertIn("This home has no GitHub repo", str(stop.exception))

    def test_refuses_a_public_repo_and_another_origin(self):
        self.private = False
        with self.assertRaises(SystemExit) as stop:
            publish.run(self.home, runner=self.runner)
        self.assertIn("is not private", str(stop.exception))
        self.private = True
        git(self.home, "remote", "set-url", "origin", str(self.remote.with_name("other.git")))
        with self.assertRaises(SystemExit) as stop:
            publish.run(self.home, runner=self.runner)
        self.assertIn("origin is not the GitHub repo", str(stop.exception))

    def test_refuses_a_branch_behind_its_upstream(self):
        other = Path(self.tmp.name) / "other"
        subprocess.run(["git", "clone", "-q", str(self.remote), str(other)], check=True, env=GIT_ENV,
                       capture_output=True)
        write(other / "knowledge" / "acme" / "more.md", "# More\n")
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "more")
        git(other, "push", "-q")
        with self.assertRaises(SystemExit) as stop:
            publish.run(self.home, runner=self.runner)
        self.assertIn("0 ahead and 1 behind", str(stop.exception))


class SetTableTest(unittest.TestCase):
    def test_keys_comments_and_other_tables_stay(self):
        text = ('[memory]\ncompose_project = "m"\n\n[judge]\nchannel = "off"       # off sends no note text\n\n'
                '[kit]\nversion = "v1"\n')
        out = judge_setup.set_table(text, "judge", {"channel": "claude-cli", "model": "claude-haiku-5-5"})
        self.assertEqual(out, '[memory]\ncompose_project = "m"\n\n[judge]\nchannel = "claude-cli"       '
                              '# off sends no note text\nmodel = "claude-haiku-5-5"\n\n[kit]\nversion = "v1"\n')
        self.assertEqual(judge_setup.set_table("", "judge", {"channel": "off"}), '[judge]\nchannel = "off"\n')
        self.assertTrue(judge_setup.set_table('[kit]\nversion = "v1"\n', "judge", {"channel": "off"})
                        .endswith('version = "v1"\n\n[judge]\nchannel = "off"\n'))


class Channel:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def ask(self, system, schema, text):
        self.calls.append(text)
        return self.answer


class JudgeSetupTest(unittest.TestCase):
    def test_the_test_call_sends_the_fixed_text_only(self):
        setup = judge_channel.Settings(channel="claude-cli")
        good = Channel({"verdict": "stale", "pair": 1, "reason": "the port moved"})
        with mock.patch.object(judge_channel, "open_channel", return_value=good):
            line, passed = judge_setup.test_call(setup, {})
        self.assertTrue(passed, line)
        self.assertIn("port 2222", good.calls[0])
        with mock.patch.object(judge_channel, "open_channel", return_value=Channel({"verdict": "ok", "reason": "x"})):
            line, passed = judge_setup.test_call(setup, {})
        self.assertFalse(passed)
        self.assertIn("Expected stale", line)

    def test_setup_writes_the_table_and_names_the_next_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            git(home, "init", "-q", "-b", "main")
            write(home / "knowledge" / "acme" / "box.md", "# Box\n")
            write(home / "scrat.toml", '[judge]\nchannel = "off"   # off sends no note text\n')
            env = {k: v for k, v in GIT_ENV.items() if not k.startswith("SCRAT_")}
            out = subprocess.run([sys.executable, "-m", "scrat", "--home", str(home), "judge", "setup", "--channel",
                                  "claude-cli", "--no-test"], capture_output=True, text=True, encoding="utf-8",
                                 env={**env, "SCRAT_STATE_DIR": str(home / "state")}, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn('channel = "claude-cli"   # off sends no note text',
                          (home / "scrat.toml").read_text(encoding="utf-8"))
            self.assertIn("Next: give each item of eval/judge-gate.toml a label", out.stdout)
            self.assertIn("through Claude Code", out.stdout)


if __name__ == "__main__":
    unittest.main()
