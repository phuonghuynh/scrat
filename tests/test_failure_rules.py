"""Tests of the failure rules: the shape of a command, the pair of a failure and its fix, the rules file, and the hooks end to
end with a temp notes repo. No network."""
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scrat import command_shape as cs
from scrat import failures
from scrat import rules
from tests.test_hooks import env_for, make_home, run_hook

DAY = date(2026, 12, 24)


def shape(command):
    return [cs.shape(part, which=lambda name: None) for part in cs.segments(command)]


def fail(command, error, code=1, cfg=None):
    return failures.describe(command, f"Exit code {code}\n{error}", "Bash", cfg)


class ShapeTest(unittest.TestCase):
    def test_values_become_placeholders(self):
        for command, expected in (
                ("sed -i 's/a/b/' notes.md", "sed -i <str> <path>"), ("sed -i '' 's/a/b/' x.md", "sed -i <empty> <str> <path>"),
                ("git commit -m \"fix: Jane Doe\"", "git commit -m <str>"), ("git checkout jane-doe", "git checkout <arg>"),
                ("grep -rn foo --include=*.py src/", "grep -rn <arg> --include=<glob> <path>"),
                ("curl https://x.example/a?b=1 -o out", "curl <url> -o <arg>"), ("head -20 a.txt b.txt", "head -<n> <path>+"),
                ("/opt/jane/run.sh 12", "<path> <n>"), ("janedoe now", "<program> <arg>"), ("mysql -pS3cret", "<program> -<x>"),
                ("git log --author=jane", "git log --author=<arg>"), ("API_KEY=abc123 python x.py", "python <path>")):
            self.assertEqual(shape(command), [expected], command)

    def test_split(self):
        self.assertEqual(shape("cd /a && ls -la | head -5; echo 'a; b' 2>/dev/null > out.txt"),
                         ["cd <path>", "ls -la", "head -<n>", "echo <str>"])
        self.assertEqual(shape("cat > f <<'EOF'\nJane Doe; rm x\nEOF\nls a.md"), ["cat", "ls <path>"])
        self.assertEqual(shape('for f in a b; do sed -n 1p "$f"; done'), ["sed -n <arg> <str>"])
        self.assertEqual(shape("echo $(date -d now; ls) x # jane doe"), ["echo <var> <arg>"])
        self.assertEqual(shape("ls 2>&1 | tail -3 &"), ["ls", "tail -<n>"])
        self.assertEqual(shape("'unclosed"), ["<program>"])

    def test_no_value_stays(self):
        command = ("curl -H 'X-Name: SECRET' https://SECRET.example --data-SECRET=1 -SECRET SECRET=1 "
                   "./SECRET $SECRET SECRET && SECRET SECRET; git SECRET; docker run SECRET:1 --SECRET")
        self.assertNotIn("SECRET", " ".join(shape(command)))


class PairTest(unittest.TestCase):
    def test_error_class_and_part(self):
        self.assertEqual(fail("cd /x && sed -i 's/a/b/' f.md && ls", 'sed: 1: "f.md\n": invalid command code f\nusage'),
                         {"shape": "sed -i <str> <path>", "class": "syntax"})
        self.assertEqual(fail("ls a; grep -rn x --include=*.py .", "(eval):1: no matches found: --include=*.py"),
                         {"shape": "grep -rn <arg> --include=<glob> <path>", "class": "no-match"})
        self.assertEqual(fail("echo hi; python x.py", "hi\nzsh: command not found: python", 127),
                         {"shape": "python <path>", "class": "command-not-found"})
        self.assertEqual(fail("date -d yesterday", "date: illegal option -- d\nusage: date"),
                         {"shape": "date -d <arg>", "class": "unknown-option"})

    def test_nothing_is_kept(self):
        for command, error, code in (
                ("grep x f.md", "", 1), ("ls nofile", "ls: nofile: No such file or directory", 1),
                ("npm test", "3 tests failed", 1),                                            # a result, not a wrong command
                ("sed -n 1,9p notes.md | head -3; false", "The page says: unknown option, usage: x", 1),   # normal output
                ("a.sh | b.sh", "syntax error", 2),                                           # which one is not known
                ("scrat creds run X -- foo --bad", "foo: unknown option --bad", 2),
                ("sops -d x", "sops: unknown option", 2), ("true", "", 0)):
            self.assertIsNone(fail(command, error, code), command)

    def test_fixed_shape(self):
        sed = {"shape": "sed -i <str> <path>", "class": "syntax"}
        self.assertEqual(failures.fixed_shape(sed, "sed -i '' 's/a/b/' f.md"), (True, "sed -i <empty> <str> <path>"))
        self.assertEqual(failures.fixed_shape(sed, "sed -i 's/a/c/' f.md"), (True, None))
        self.assertEqual(failures.fixed_shape(sed, "ls"), (False, None))
        python = {"shape": "python <path>", "class": "command-not-found"}
        self.assertEqual(failures.fixed_shape(python, "python3 x.py"), (True, "python3 <path>"))

    def test_group(self):
        self.assertEqual(failures.group_of("no-match", "ls <glob>"), "no-match")
        self.assertEqual(failures.group_of("unknown-option", "date -d <arg>"), "unknown-option date")
        self.assertIsNone(failures.group_of("file-not-found", "wc <path>"))
        self.assertIsNone(failures.group_of("command-not-found", "<program> <arg>"))


class MatchTest(unittest.TestCase):
    RULES = [{"id": "sed", "action": "deny", "os": ["mac"], "fix": "Give a suffix.",
              "match": r"sed\s+(?:-[A-Za-z]+\s+)*-i\s+(?!(?:''|\"\"|\.\w+)(?:\s|$))"},
             {"id": "date", "action": "deny", "os": ["mac"], "fix": "Use -v.", "match": r"date\s+-d(?:\s|$)"},
             {"id": "glob", "action": "hint", "os": ["mac"], "fix": "Quote it.", "match": r".", "class": "no-match"}]

    def match(self, command, action="deny", kind=None):
        return (failures.matching(command, "Bash", action, self.RULES, "mac", kind) or {}).get("id")

    def test_rules_are_good(self):
        for rule in self.RULES:
            self.assertEqual(failures.problems_of(rule), [], rule["id"])

    def test_deny(self):
        for command, expected in (("cd a && sed -i 's/a/b/' f", "sed"), ("sed -E -i s/a/b/ f", "sed"),
                                  ("ls | cat; date -d yesterday", "date")):
            self.assertEqual(self.match(command), expected, command)
        for command in ("grep -rn x --include='*.py' .", "grep -rn x --include=\"*.py\" .", "sed -i '' 's/a/b/' f",
                        "sed -i \"\" -e s/a/b/ f", "sed -i.bak s/a/b/ f", "sed -i .bak s/a/b/ f", "sed -n 1p f", "date +%F",
                        "echo 'date -d yesterday'", "git commit -m 'sed -i s/a/b/ f'",
                        "cat > x.sh <<EOF\ndate -d now\nEOF"):
            self.assertIsNone(self.match(command), command)

    def test_other_system_and_class(self):
        self.assertIsNone(failures.matching("date -d now", "Bash", "deny", self.RULES, "linux"))
        self.assertEqual(self.match("ls *.x", "hint", "no-match"), "glob")
        self.assertIsNone(self.match("ls *.x", "hint", "file-not-found"))


class RulesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.file = base / "agents" / "tool-rules.toml"
        for patch in (mock.patch.object(failures, "rules_file", lambda: self.file),
                      mock.patch.dict(os.environ, {"SCRAT_LOG_DIR": str(base / "logs" / "recall")})):
            patch.start()
            self.addCleanup(patch.stop)

    def log(self, event, day=DAY, session="s", **fields):
        from datetime import datetime
        failures.write({"device": "test"}, session, event, datetime(day.year, day.month, day.day, 9).astimezone(), **fields)

    def run_rules(self, *args):
        return rules.change(rules.parser().parse_args(args), DAY)

    def test_candidates(self):
        for name in ("a", "b"):
            self.log("failure", session=name, shape="date -d <arg>", **{"class": "unknown-option"})
        self.log("pair", failed="date -d <arg>", fixed="date -<x>", **{"class": "unknown-option"})
        self.log("failure", shape="jq <arg>", **{"class": "syntax"})
        text, facts = rules.review(DAY)
        self.assertEqual(facts, {"rule_candidates": 1, "old_rules": 0})
        self.assertIn("**unknown-option date**: 2 failures in 2 sessions (test)", text)
        self.assertIn("worked next: `date -<x>`", text)
        self.assertIn("Last 7 days: 3 failed commands", text)
        self.assertEqual(rules.review(DAY, True)[1]["rule_candidates"], 2)
        name = rules.candidate_id("unknown-option date")
        with self.assertRaises(SystemExit):                      # a candidate has no match and no fix of its own
            self.run_rules("accept", name, "--apply")
        options = ("--match", r"date\s+-d", "--fix", 'Use "date -v".', "--action", "deny")
        self.assertIn("Preview", self.run_rules("accept", name, *options))
        self.assertFalse(self.file.exists())
        self.run_rules("accept", name, *options, "--apply")
        self.assertEqual(failures.load_rules()[1][0], {"id": "r001", "match": r"date\s+-d", "action": "deny",
                                                       "fix": 'Use "date -v".', "from": name, "added": "2026-12-24"})
        self.assertEqual(rules.review(DAY)[1]["rule_candidates"], 0)

    def test_reject_keep_remove(self):
        for shape in ("date -d <arg>", "jq <arg>"):
            self.log("failure", shape=shape, **{"class": "unknown-option"})
        first, second = (rules.candidate_id(f"unknown-option {name}") for name in ("date", "jq"))
        self.run_rules("reject", first, "--apply")
        self.assertNotIn(first, rules.review(DAY, True)[0])
        options = ("--match", r"jq\s", "--fix", "Read man jq.", "--action", "hint")
        self.run_rules("accept", second, *options, "--apply")
        for bad in (("accept", second, *options), ("reject", second), ("accept", "c-none", *options), ("reject", "c-none"),
                    ("keep", "r009"), ("remove", "r009")):
            with self.assertRaises(SystemExit):
                self.run_rules(*bad)
        later = date(2027, 4, 1)
        self.assertEqual(rules.review(later)[1]["old_rules"], 1)
        self.log("rule_hit", day=date(2027, 3, 1), rule="r001", action="deny")
        self.assertEqual(rules.review(later)[1]["old_rules"], 0)
        self.run_rules("keep", "r001", "--apply")
        self.run_rules("remove", "r001", "--apply")
        data = failures.load_rules()[0]
        self.assertEqual((data.get("rule", []), [r["id"] for r in data["rejected"]]), ([], [first]))

    def test_bad_rules(self):
        self.assertEqual(rules.check(), ("0 rules, all good.", 0))
        self.file.parent.mkdir(parents=True)
        self.file.write_text('[[rule]]\nid = "r1"\nmatch = "("\nfix = "x"\naction = "deny"\n\n[[rule]]\nid = "r2"\n'
                             'match = ".*"\nfix = "x"\naction = "deny"\n', encoding="utf-8")
        self.assertEqual(failures.load_rules()[1], [])
        text, code = rules.check()
        self.assertEqual(code, 1)
        self.assertIn("not a regular expression", text)
        self.assertIn("fits each command", text)


class HookFlowTest(unittest.TestCase):
    """The real hook command: a failure, its fix, a refused command and a hint."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(os.path.realpath(self.tmp.name))
        self.home = make_home(self.base)
        (self.home / "scrat.local.toml").write_text('device = "test"\n', encoding="utf-8")
        self.env = env_for(self.base, self.home, SCRAT_LOG_DIR=str(self.base / "logs" / "recall"))

    def call(self, event, command, session="s1", **more):
        data = {"session_id": session, "cwd": str(self.base), "tool_name": "Bash", "tool_input": {"command": command}, **more}
        out = run_hook(self.env, event, data)
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        return json.loads(out.stdout)["hookSpecificOutput"] if out.stdout.strip() else None

    def rows(self):
        return [json.loads(line) for file in (self.base / "logs" / "failures").rglob("*.jsonl")
                for line in file.read_text(encoding="utf-8").splitlines()]

    def test_flow(self):
        bad, error = "sort --JaneDoe=1 --zz jane.txt", "Exit code 2\nsort: unrecognized option --zz for JaneDoe"
        self.assertIsNone(self.call("failure", bad, error=error))
        self.assertIsNone(self.call("record", "ls", tool_response={"stdout": ""}))
        self.assertIsNone(self.call("record", "sort -r jane.txt", tool_response={"stdout": "JaneDoe"}))
        self.assertEqual([(r["event"], r.get("failed", r.get("shape")), r.get("fixed")) for r in self.rows()],
                         [("failure", "sort -<x>=<n> --zz <path>", None),
                          ("pair", "sort -<x>=<n> --zz <path>", "sort -r <path>")])
        kept = "".join(f.read_text(encoding="utf-8") for folder in ("logs", "state")
                       for f in (self.base / folder).rglob("*.json*"))
        self.assertNotIn("jane", kept.lower())                         # no command and no error text in a file
        self.call("failure", bad, error=error, is_interrupt=True)
        self.call("failure", bad, session="s2", error=error)
        for _ in range(3):
            self.call("record", "ls", session="s2", tool_response={})
        self.call("record", "sort -r x", session="s2", tool_response={})      # too late: no pair
        self.assertEqual([r["event"] for r in self.rows()], ["failure", "pair", "failure"])

    def test_hidden_failure(self):
        text = "(eval):1: no matches found: --include=*.jane"
        self.assertIsNone(self.call("record", "grep -rn x --include=*.jane . | head", tool_response={"stdout": text}))
        self.assertIsNone(self.call("record", "grep -rn x --include='*.jane' .", tool_response={"stdout": "a"}))
        self.assertIsNone(self.call("record", "cat log.txt", tool_response={"stdout": "x (eval):1: no matches found: y"}))
        self.assertEqual([(r["event"], r.get("hidden")) for r in self.rows()], [("failure", True), ("pair", None)])
        self.assertNotIn("jane", json.dumps(self.rows()))
        file = self.home / "agents" / "tool-rules.toml"
        file.parent.mkdir()
        file.write_text(rules.render({"rule": [{"id": "r001", "match": ".", "class": "no-match", "action": "hint",
                                                "fix": "Quote it."}]}), encoding="utf-8")
        out = self.call("record", "ls *.jane | head", tool_response={"stdout": "(eval):1: no matches found: *.jane"})
        self.assertEqual((out["hookEventName"], out["additionalContext"]), ("PostToolUse", "scrat failure rule r001: Quote it."))

    def test_rules_at_work(self):
        file = self.home / "agents" / "tool-rules.toml"
        file.parent.mkdir()
        file.write_text(rules.render({"rule": [
            {"id": "r001", "match": r"badtool\s", "action": "deny", "fix": "Use goodtool."},
            {"id": "r002", "match": r"sort\s", "action": "hint", "class": "unknown-option", "fix": "Read man sort."}]}),
            encoding="utf-8")
        out = self.call("guard", "cd x && badtool y")
        self.assertEqual((out["permissionDecision"], out["permissionDecisionReason"]),
                         ("deny", "scrat failure rule r001: Use goodtool."))
        self.assertIsNone(self.call("guard", "echo 'badtool y'"))
        out = self.call("failure", "sort --zz a", error="Exit code 2\nsort: unrecognized option --zz")
        self.assertEqual(out["additionalContext"], "scrat failure rule r002: Read man sort.")
        self.assertIsNone(self.call("failure", "sort a", error="Exit code 2\nsort: a: No such file or directory"))
        self.assertEqual([(r["rule"], r["action"]) for r in self.rows() if r["event"] == "rule_hit"],
                         [("r001", "deny"), ("r002", "hint")])
        self.assertEqual(self.call("guard", "scrat rules accept c-123456 --apply")["permissionDecision"], "ask")
        self.assertIsNone(self.call("guard", "scrat rules accept c-123456"))
        self.assertEqual(self.call("guard", "sops -d x")["permissionDecision"], "deny")

    def test_bad_rules_file_keeps_the_guards(self):
        (self.home / "agents").mkdir()
        (self.home / "agents" / "tool-rules.toml").write_text("[[rule", encoding="utf-8")
        data = {"session_id": "s", "tool_name": "Bash", "tool_input": {"command": "ls"}}
        out = run_hook(self.env, "guard", data)
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        self.assertIn("scrat hook guard (rules)", out.stderr)
        self.assertEqual(self.call("guard", "sops -d x")["permissionDecision"], "deny")

    def test_command_line(self):
        out = subprocess.run([sys.executable, "-m", "scrat", "--home", str(self.home), "rules", "check"], env=self.env,
                             capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout.strip()), (0, "0 rules, all good."))


if __name__ == "__main__":
    unittest.main()
