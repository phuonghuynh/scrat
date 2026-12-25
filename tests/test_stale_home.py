"""Tests of a home with no scrat.toml, such as an old SCRAT_HOME after a move: a command stops and writes nothing. Each
test uses temp folders only."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class StaleHomeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(os.path.realpath(self.tmp.name))
        self.claude = self.base / "claude"
        self.claude.mkdir()
        (self.claude / "CLAUDE.md").write_text("My rules.\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k not in ("SCRAT_HOME", "SCRAT_MAP", "SCRAT_LOCAL_MAP")}
        self.env = {**env, "CLAUDE_CONFIG_DIR": str(self.claude), "CODEX_HOME": str(self.base / "codex"),
                    "SCRAT_STATE_DIR": str(self.base / "state"), "SCRAT_NO_SYNC": "1", "SCRAT_NO_PULL": "1"}

    def scrat(self, *args, home="gone"):
        return subprocess.run([sys.executable, "-m", "scrat", "--home", str(self.base / home), *args], cwd=ROOT,
                              env=self.env, input="", capture_output=True, text=True, timeout=60)

    def files(self):
        return {p.relative_to(self.base).as_posix(): p.read_bytes() for p in self.base.rglob("*") if p.is_file()}

    def test_commands_stop_and_write_nothing(self):
        (self.base / "empty").mkdir()
        before = self.files()
        for home in ("gone", "empty"):
            for args in (("install",), ("install", "--apply"), ("sync", "--apply-only"), ("tasks", "log", "x"),
                         ("rules", "review"), ("creds", "list"), ("publish", "--dry-run"), ("notes", "build", "--apply")):
                out = self.scrat(*args, home=home)
                self.assertEqual(out.returncode, 1, (args, out.stdout, out.stderr))
                self.assertIn("is not a scrat home", out.stderr)
        self.assertEqual(self.files(), before)                    # CLAUDE.md is the same, and no settings.json
        self.assertFalse((self.base / "gone").exists())

    def test_what_still_works(self):
        for args in (("--version",), ("tasks", "--help"), ("check-links", str(self.base))):
            self.assertEqual(self.scrat(*args).returncode, 0, args)
        self.assertIn("no folder", self.scrat("doctor", "config").stdout)
        home = self.base / "home"
        home.mkdir()
        (home / "scrat.toml").write_text("", encoding="utf-8")
        out = self.scrat("install", home="home")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("Preview only", out.stdout)


if __name__ == "__main__":
    unittest.main()
