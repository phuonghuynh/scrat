"""Tests of the commands of the quality loop and the trace (quality.py): the trace compose file of the package, the
key check of `trace up`, the Compose calls, the plan of `trace rebuild`, the judge when it is off, and the worklog
step with no calendar. Temp folders and fake runs only: no Docker, no network."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scrat import judge_channel
from scrat import quality


def scrat(home, *args, env=None):
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("LANGFUSE_LOCAL_", "SCRAT_"))}
    return subprocess.run([sys.executable, "-m", "scrat", "--home", str(home), *args], capture_output=True,
                          text=True, encoding="utf-8", env={**clean, "SCRAT_STATE_DIR": str(home / "state"),
                                                            **(env or {})}, timeout=60)


class ComposeTest(unittest.TestCase):
    def test_the_trace_stack_ships_with_the_package(self):
        text = quality.TRACE_FILE.read_text(encoding="utf-8")
        self.assertIn("name: agent-trace", text)                  # the volumes of a running stack stay
        self.assertTrue((quality.TRACE_FILE.parent / "clickhouse" / "system-logs.xml").is_file())
        required = set(re.findall(r"\$\{(LANGFUSE_LOCAL_[A-Z_]+):\?", text))
        self.assertEqual(required, set(quality.TRACE_KEYS))
        self.assertNotIn("creds.py", text)

    def test_ps_and_down_need_no_keys(self):
        calls = []

        def run(args, **kwargs):
            calls.append((args, kwargs))
            return subprocess.CompletedProcess(args, 0, "", "")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(quality.subprocess, "run", run), \
                mock.patch.dict(os.environ, {}, clear=False):
            for key in quality.TRACE_KEYS:
                os.environ.pop(key, None)
            self.assertEqual(quality.trace(Path(tmp), "ps"), 0)
            self.assertEqual(quality.trace(Path(tmp), "down"), 0)
        self.assertEqual([c[0][-1] for c in calls], ["ps", "down"])
        self.assertEqual(list(calls[0][0][:4]), ["docker", "compose", "-f", str(quality.TRACE_FILE)])
        self.assertTrue(all(calls[0][1]["env"][k] == "unused" for k in quality.TRACE_KEYS))

    def test_rebuild_without_apply_is_a_plan(self):
        with mock.patch.object(quality.subprocess, "run") as run, mock.patch("builtins.print") as shown:
            self.assertEqual(quality.trace(Path("."), "rebuild"), 0)
        run.assert_not_called()
        self.assertIn("type agent-trace", shown.call_args_list[-1][0][0])


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / "scrat.toml").write_text('[trace]\ncredential = "acme/langfuse"\n', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_trace_up_names_the_credential_when_keys_are_missing(self):
        out = scrat(self.home, "trace", "up")
        self.assertEqual(out.returncode, 1)
        self.assertIn("11 Langfuse keys are missing", out.stderr)
        self.assertIn(f'creds run acme/langfuse -- scrat --home "{self.home.resolve().as_posix()}" trace up',
                      out.stderr)

    def test_the_judge_is_off_by_default(self):
        out = scrat(self.home, "judge")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), judge_channel.OFF_TEXT)

    def test_the_worklog_step_needs_a_calendar(self):
        with self.assertRaises(SystemExit) as stop:
            quality.worklog_step(self.home, {}, {}, None, True)          # not a git repo: no project
        self.assertIn("no task calendar", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
