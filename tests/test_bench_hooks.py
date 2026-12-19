"""Tests of the hook behavior benchmark (scrat bench hooks): the file checks, the numbers, and one full run through
the real hook command. The full run is the benchmark itself: each session and guard call must give its expected answer."""
from datetime import date
from pathlib import Path
import tempfile
import unittest

from scrat.bench import hooks


class LoadTest(unittest.TestCase):
    def test_the_sessions_and_calls(self):
        sessions, guards = hooks.load()
        self.assertGreaterEqual(len(sessions), 15)
        self.assertGreaterEqual(len(guards), 20)
        expects = {g["expect"] for g in guards}
        self.assertEqual(expects, {"deny", "ask", "none"})            # each answer is in the set
        self.assertTrue({"block", "pass"} <= {s["stop"] for x in sessions for s in x["steps"] if "stop" in s})

    def test_a_bad_file_names_each_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hooks.toml"
            path.write_text('[[session]]\nid = "a"\nsteps = [{edit = "nope/x.py"}, {stop = "maybe"}]\n'
                            '[[session]]\nid = "a"\nsteps = [{edit = "app/x.py", read = "app/y.md"}]\n'
                            '[[guard]]\nid = "g"\ntool = "Bash"\ninput = {command = "ls"}\nexpect = "allow"\n',
                            encoding="utf-8")
            with self.assertRaises(SystemExit) as raised:
                hooks.load(path)
        text = str(raised.exception)
        for part in ("a path starts with a repo", "stop is block or pass", "used once", "no stop step",
                     "a step has one of", "expect (deny, ask or none)"):
            self.assertIn(part, text)


class NumbersTest(unittest.TestCase):
    def test_totals_and_report(self):
        checks = [{"kind": "stop", "id": "s1#1", "expect": "block", "got": "pass", "ok": False},
                  {"kind": "stop", "id": "s1#2", "expect": "pass", "got": "pass", "ok": True},
                  {"kind": "guard", "id": "g1", "expect": "none", "got": "ask", "ok": False},
                  {"kind": "guard", "id": "g2", "expect": "deny", "got": "ask", "ok": False}]
        total = hooks.totals(checks, {"finish": [10.0, 30.0], "guard": [20.0]})
        self.assertEqual((total["sessions"], total["checks"], total["correct"], total["missed"], total["false"]),
                         (1, 4, 1, 1, 1))                         # deny against ask is wrong, but no miss
        self.assertEqual((total["median_ms"], total["p95_ms"], total["events"]),
                         (20.0, 30.0, {"finish": 20.0, "guard": 20.0}))
        text = hooks.report(total, checks, {"time": "t", "kit": "k", "machine": "m"})
        self.assertIn("1 of 4 correct; 1 missed stops, 1 false stops.", text)
        self.assertIn("- guard g2: expected deny, got ask", text)


class RunTest(unittest.TestCase):
    def test_the_full_benchmark(self):
        with tempfile.TemporaryDirectory() as tmp:
            results = Path(tmp) / "results.md"
            text, total = hooks.run(results, "test", today=date.today())
            self.assertIn("| test |", results.read_text(encoding="utf-8"))
        self.assertEqual(total["correct"], total["checks"], text)
        self.assertEqual((total["missed"], total["false"]), (0, 0))
        self.assertEqual(set(total["events"]), {"start", "record", "finish", "guard"})


if __name__ == "__main__":
    unittest.main()
