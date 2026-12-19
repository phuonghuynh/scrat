"""Tests of the `scrat` command. Run: uv run python -m unittest discover -s tests"""
import contextlib
import io
import unittest

from scrat import __version__, cli


class CliTest(unittest.TestCase):
    def test_version(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
            cli.main(["--version"])
        self.assertEqual(stop.exception.code, 0)
        self.assertEqual(out.getvalue().strip(), f"scrat {__version__}")

    def test_no_command_prints_help(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main([]), 0)
        self.assertIn("usage: scrat", out.getvalue())

    def test_unknown_command_fails(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
            cli.main(["nothing-here"])
        self.assertEqual(stop.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
