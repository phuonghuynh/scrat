"""Tests of scrat.device_sync: the pull on temp repos, the daily start, the note, and the apply step in a temp home.
No network; nothing outside temp folders changes."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from scrat import device_sync, hook_setup


def git(path, *args):
    subprocess.run(["git", "-C", str(path), "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
                   check=True, capture_output=True)


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(os.path.realpath(self.tmp.name))
        self.env = mock.patch.dict(os.environ, {"SCRAT_STATE_DIR": str(self.base / "state"),
                                                "CLAUDE_CONFIG_DIR": str(self.base / "claude"),
                                                "CODEX_HOME": str(self.base / "codex")})
        self.env.start()
        os.environ.pop("SCRAT_NO_SYNC", None)
        os.environ.pop("SCRAT_NO_PULL", None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()


class PullTest(Env):
    def setUp(self):
        super().setUp()
        remote, self.mine, self.other = self.base / "remote.git", self.base / "mine", self.base / "other"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
        subprocess.run(["git", "clone", "-q", str(remote), str(self.other)], check=True, capture_output=True)
        git(self.other, "checkout", "-q", "-b", "main")
        (self.other / "a.txt").write_text("one\n")
        git(self.other, "add", ".")
        git(self.other, "commit", "-q", "-m", "one")
        git(self.other, "push", "-q", "-u", "origin", "main")
        subprocess.run(["git", "clone", "-q", str(remote), str(self.mine)], check=True, capture_output=True)

    def push_change(self, text):
        (self.other / "a.txt").write_text(text)
        git(self.other, "commit", "-q", "-am", text.strip())
        git(self.other, "push", "-q")

    def test_fast_forward_then_a_blocked_pull_changes_nothing(self):
        self.push_change("two\n")
        before, after, error = device_sync.pull(self.mine)
        self.assertIsNone(error)
        self.assertNotEqual(before, after)
        self.assertEqual((self.mine / "a.txt").read_text(), "two\n")
        self.push_change("three\n")
        (self.mine / "a.txt").write_text("my local edit\n")                    # a local change in the way
        before, after, error = device_sync.pull(self.mine)
        self.assertIsNotNone(error)
        self.assertEqual(before, after)
        self.assertEqual((self.mine / "a.txt").read_text(), "my local edit\n")   # nothing discarded

    def test_no_pull_off_main_or_with_no_upstream(self):
        git(self.mine, "checkout", "-q", "-b", "work")
        self.assertIn("not main", device_sync.pull(self.mine)[2])
        git(self.mine, "checkout", "-q", "main")
        git(self.mine, "branch", "-q", "--unset-upstream")
        self.assertIn("no upstream", device_sync.pull(self.mine)[2])


class DailyStartTest(Env):
    def test_first_start_of_a_day_only_and_the_switches(self):
        now = datetime(2026, 12, 17, 9, 0).timestamp()
        home = self.base / "notes"
        with mock.patch.object(device_sync.subprocess, "Popen") as popen:
            self.assertTrue(device_sync.start_background(home, {}, now))
            self.assertEqual(popen.call_args[0][0][1:], ["-m", "scrat", "--home", str(home), "sync"])
            self.assertFalse(device_sync.start_background(home, {}, now + 3600 * 10))         # the same day
            self.assertTrue(device_sync.start_background(home, {}, datetime(2026, 12, 18, 0, 5).timestamp()))
            self.assertFalse(device_sync.start_background(home, {"auto_sync": False}, now + 86400 * 3))
            os.environ["SCRAT_NO_SYNC"] = "1"
            self.assertFalse(device_sync.start_background(home, {}, now + 86400 * 5))
        self.assertEqual(popen.call_count, 2)

    def test_the_note_shows_once(self):
        self.assertEqual(device_sync.note({}), "")
        done = (datetime.now() - timedelta(minutes=5)).timestamp()
        device_sync.write_state(finished=done, commits=3, applied=["hooks"], error=None)
        self.assertIn("pulled 3 commits, installed hooks. New hooks load in the next session.", device_sync.note({}))
        self.assertEqual(device_sync.note({}), "")                                         # once
        device_sync.write_state(finished=done + 60, commits=0, applied=[], error="Not possible to fast-forward")
        self.assertIn("the pull stopped: Not possible to fast-forward. Tell the user", device_sync.note({}))
        device_sync.write_state(finished=done + 120, commits=1, applied=[], error=None)
        self.assertEqual(device_sync.note({"auto_sync": False}), "")


class ApplyTest(Env):
    def test_apply_in_a_temp_home_then_nothing_more(self):
        home = self.base / "notes"
        (home / "agents" / "claude" / "skills" / "demo").mkdir(parents=True)
        (home / "agents" / "claude" / "skills" / "demo" / "SKILL.md").write_text("x")
        local = home / "scrat.local.toml"
        local.write_text("")
        with mock.patch.object(hook_setup, "ready", return_value=True):
            first = device_sync.apply(home, local)
            self.assertEqual(first, ["hooks and SCRAT_HOME", "1 agent files"])
            settings = json.loads((self.base / "claude" / "settings.json").read_text())
            self.assertIn("SessionStart", settings["hooks"])
            self.assertEqual(device_sync.apply(home, local), [])                            # in step now
        with mock.patch.object(hook_setup, "ready", return_value=False):
            (self.base / "claude" / "settings.json").write_text("{}")
            self.assertEqual(device_sync.apply(home, local), [])                            # no hooks before S5


class KitPinTest(unittest.TestCase):
    def test_drift_and_install(self):
        from scrat import device_sync as ds
        cfg = {"kit": {"version": "v9.9.9"}}
        self.assertEqual(ds.pinned({}), None)
        self.assertEqual(ds.kit_drift({}), "")
        self.assertEqual(ds.kit_drift({"kit": {"version": "v1.2.3"}}, installed="1.2.3"), "")
        self.assertEqual(ds.kit_drift(cfg, installed="0.1.0"), "kit 0.1.0, pinned v9.9.9")
        calls = []

        def run(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "", "")
        uv = lambda name: "/bin/uv"                                                           # noqa: E731
        self.assertEqual(ds.install_kit(cfg, run, uv, windows=False), "kit v9.9.9")
        self.assertEqual(calls, [["/bin/uv", "tool", "install", "--force",
                                  "git+https://github.com/phuonghuynh/scrat@v9.9.9"]])
        source = {"kit": {"version": "v9.9.9", "source": "git+https://example.com/fork/scrat"}}
        ds.install_kit(source, run, uv, windows=False)
        self.assertEqual(calls[-1][-1], "git+https://example.com/fork/scrat@v9.9.9")
        self.assertEqual(ds.kit_command(source), "uv tool install --force git+https://example.com/fork/scrat@v9.9.9")
        extras = {"kit": {"version": "v9.9.9", "extras": ["quality"]}}               # a new install keeps them
        ds.install_kit(extras, run, uv, windows=False)
        self.assertEqual(calls[-1][-1], "scrat[quality] @ git+https://github.com/phuonghuynh/scrat@v9.9.9")
        self.assertEqual(ds.kit_command(extras), 'uv tool install --force '
                         '"scrat[quality] @ git+https://github.com/phuonghuynh/scrat@v9.9.9"')
        self.assertEqual(ds.install_kit(cfg, run, lambda name: None, windows=False),
                         "kit v9.9.9 failed (no uv command)")
        failed = lambda args, **kwargs: subprocess.CompletedProcess(args, 2, "", "")      # noqa: E731
        self.assertEqual(ds.install_kit(cfg, failed, uv, windows=False), "kit v9.9.9 failed (uv exit 2)")
        self.assertEqual(ds.install_kit({}, run, uv, windows=False), "")                   # no pin: nothing
        count = len(calls)                                  # Windows: no install, the line names the command
        self.assertEqual(ds.install_kit(cfg, run, uv, windows=True), "kit v9.9.9 not installed (Windows: run uv tool "
                         "install --force git+https://github.com/phuonghuynh/scrat@v9.9.9)")
        self.assertEqual(len(calls), count)

    def test_load_reads_the_local_file_on_top(self):
        from scrat import device_sync as ds
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "scrat.toml").write_text('[kit]\nversion = "v0.1.1"\n', encoding="utf-8")
            (home / "scrat.local.toml").write_text('[kit]\nversion = "v0.2.0"\n', encoding="utf-8")
            self.assertEqual(ds.pinned(ds.load(home)), "v0.2.0")
            (home / "scrat.toml").write_text("not toml [", encoding="utf-8")
            self.assertEqual(ds.load(home), {})


if __name__ == "__main__":
    unittest.main()
