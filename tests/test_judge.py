"""Tests of the verdict judge (judge v2): the rule, gate candidates from verdicts and git
history, the prompts and the request, the quote check, the gate with labels, the weekly sample and its scores; the
judge channels: off, claude-api, claude-cli. A temp git repo, one fake server on 127.0.0.1 for the
Messages API and Langfuse, and a fake claude command: no Docker, no model, no network. Run with
`python -m unittest tests.test_judge`."""
from dataclasses import replace
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
from scrat import judge
from scrat import judge_channel
from scrat import reads
from scrat import trace_export

PAGE_OK = {"verdict": "ok", "fact": "", "source": "", "reason": "no contradiction"}
FAKE_CLAUDE = r"""
import json, sys
args, text = sys.argv[1:], sys.stdin.read()
with open(sys.argv[0] + ".calls", "a") as out:
    out.write(json.dumps({"args": args, "stdin": text}) + "\n")
schema = json.loads(args[args.index("--json-schema") + 1])
if "pair" in schema["properties"]:
    stale = "before: Port 22." in text and "after: Port 2222." in text
    answer = {"verdict": "stale" if stale else "ok", "pair": 1 if stale else 0, "reason": "port 22 now 2222"}
else:
    answer = {"verdict": "ok", "fact": "", "source": "", "reason": "no contradiction"}
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": json.dumps(answer),
                  "structured_output": answer}))
"""


def git(path, *args):
    out = subprocess.run(["git", "-C", str(path), "-c", "user.email=t@example.com", "-c", "user.name=t",
                          "-c", "core.autocrlf=false", *args],
                         check=True, capture_output=True, text=True)
    return out.stdout.strip()


class Fake(BaseHTTPRequestHandler):
    calls = []
    page_answer = PAGE_OK

    def do_GET(self):
        Fake.calls.append(("GET", self.path, None, dict(self.headers)))
        self.answer({"status": "OK"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Fake.calls.append(("POST", self.path, body, dict(self.headers)))
        if self.path.startswith("/v1/messages"):
            text = body["messages"][0]["content"]
            if body["system"] == judge.SYSTEM_CHANGES:
                stale = "before: Port 22." in text and "after: Port 2222." in text   # the old fact replaced
                answer = {"verdict": "stale" if stale else "ok", "pair": 1 if stale else 0, "reason": "port 22 now 2222"}
            else:
                answer = Fake.page_answer
            self.answer({"id": "msg_test", "type": "message", "role": "assistant", "model": body["model"],
                         "content": [{"type": "text", "text": json.dumps(answer)}], "stop_reason": "end_turn",
                         "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 5}})
        else:
            self.answer({"accepted": len(body) if isinstance(body, list) else 0, "rejected": 0})

    def answer(self, data):
        text = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)

    def log_message(self, *args):
        pass


def model_calls():
    return [c for c in Fake.calls if c[1].startswith("/v1/messages")]


class RuleTest(unittest.TestCase):
    def test_replaced_lines(self):
        self.assertEqual(judge.replaced_lines("State on 2026-12-13.\nPort 22.\n", "State on 2026-12-17.\nPort 22.\n"),
                         [])                                                 # a new date only
        self.assertEqual(judge.replaced_lines("See [a](a.md).\n", "See [a](a.md), [b](b.md).\nNew line.\n"), [])
        self.assertEqual(judge.replaced_lines("Run `tasks.py add`.\n", "Run `tasks.py log` or `tasks.py add`.\n"), [])
        self.assertEqual(judge.replaced_lines("A long line that goes away.\nKeep.\n", "Keep.\n"), [])   # removed only
        self.assertEqual(judge.replaced_lines("# T\n\nPort 22.\nOther.\n", "# T\n\nOther.\nPort 2222.\n"),
                         [("Port 22.", "Port 2222.")])                       # moved and changed
        self.assertEqual(judge.replaced_lines("Use [x](old/x.md).\n", "Use [x](new/x.md).\n"),
                         [("Use [x](old/x.md).", "Use [x](new/x.md).")])     # a link target changed

    def test_quoted(self):
        self.assertTrue(judge.quoted("the port is `2222`", "# B\n\nThe **port** is 2222.\n"))
        self.assertTrue(judge.quoted("See b for the port rule.", "See [b](b.md) for the port rule."))   # link text
        self.assertFalse(judge.quoted("the port is 8080", "The port is 2222."))
        self.assertFalse(judge.quoted("port", "The port is 2222."))          # too short to mean something


class ChannelTest(unittest.TestCase):
    def test_settings(self):
        settings = judge_channel.settings
        self.assertEqual(settings({}, {}), judge_channel.Settings("off", "claude-haiku-5-5", "medium", ""))   # none
        cfg = {"judge": {"channel": "claude-api", "model": "m", "effort": "high", "credential": "c"}}
        self.assertEqual(settings(cfg, {}), judge_channel.Settings("claude-api", "m", "high", "c"))
        self.assertEqual(settings(cfg, {judge_channel.ENV: "claude-cli"}).channel, "claude-cli")    # the variable wins
        self.assertEqual(settings(cfg, {judge_channel.ENV: "claude-cli"}, "off").channel, "off")   # the flag wins
        for bad in ({"judge": {"channel": "openai"}}, {"judge": {"effort": "huge"}}):
            with self.assertRaises(SystemExit):
                settings(bad, {})
        self.assertIsNone(judge_channel.open_channel(settings({}, {}), {}))

    def test_prompt_version(self):
        # The judge gate of 2026-12-18 passed with this version. A change of a prompt, the rule or the effort needs a
        # new gate run, and a new value here.
        self.assertEqual(judge.prompt_version(), "judge-v2-79847129")
        self.assertNotEqual(judge.prompt_version("high"), judge.prompt_version())

    def test_cli_answer(self):
        ok = {"verdict": "ok", "pair": 0, "reason": "same"}
        good = {"type": "result", "subtype": "success", "is_error": False, "structured_output": ok}
        self.assertEqual(judge_channel.cli_answer(json.dumps(good), "", 0), ok)
        self.assertIsNone(judge_channel.cli_answer(json.dumps({**good, "structured_output": None}), "", 0))
        self.assertIsNone(judge_channel.cli_answer(json.dumps({"subtype": "error_max_structured_output_retries",
                                                               "is_error": True}), "", 1))   # no answer fits
        with self.assertRaises(SystemExit):
            judge_channel.cli_answer(json.dumps({"subtype": "success", "is_error": True, "result": "Not logged in"}),
                                     "", 1)
        with self.assertRaises(SystemExit):
            judge_channel.cli_answer("", "command failed", 1)

    def test_no_claude_command(self):
        cli = judge_channel.ClaudeCli(judge_channel.Settings(channel="claude-cli"), {})
        with mock.patch.object(judge_channel.shutil, "which", return_value=None), self.assertRaises(SystemExit):
            cli.ask(judge.SYSTEM_CHANGES, judge.PAIR_SCHEMA, "text")


class JudgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(os.path.realpath(self.tmp.name))
        self.root, self.repo = root, root / "work" / "p" / "am"
        notes = self.repo / "knowledge" / "acme"
        notes.mkdir(parents=True)
        git(self.repo, "init", "-q")
        self.versions = []
        for n, port in enumerate((22, 2222, 2222)):
            (notes / "box.md").write_text(f"# Box\n\nPort {port}.\n" + ("More.\n" if n == 2 else ""), encoding="utf-8",
                                          newline="\n")                 # the blob of git, also on Windows
            git(self.repo, "add", ".")
            git(self.repo, "commit", "-q", "-m", f"box {n}")
            self.versions.append(reads.version(notes / "box.md"))
        docs = root / "work" / "p" / "d"
        (docs / "ref").mkdir(parents=True)
        git(docs, "init", "-q")
        (docs / "ref" / "a.md").write_text("# A\n\nSee [b](b.md) for the port 22 rule.\n", encoding="utf-8",
                                           newline="\n")
        (docs / "ref" / "b.md").write_text("# B\n\nThe port is 2222.\n", encoding="utf-8", newline="\n")
        git(docs, "add", ".")
        git(docs, "commit", "-q", "-m", "docs")
        self.page = reads.version(docs / "ref" / "a.md")
        (root / "map.toml").write_text("[orgs.test]\n")
        (root / "local.toml").write_text(f'work_root = "{(root / "work").as_posix()}"\ndevice = "dev1"\n',
                                         encoding="utf-8")
        self.cfg = {"work_root": str(root / "work"), "docs": {"d-docs": "p/d"},
                    "judge": {"channel": "claude-api", "credential": "test/claude"}}
        self.setup = judge_channel.settings(self.cfg, {})
        self.saved = {k: os.environ.get(k) for k in ("SCRAT_LOG_DIR", "SCRAT_STATE_DIR",
                                                     "SCRAT_MAP", "SCRAT_LOCAL_MAP")}
        os.environ.update({"SCRAT_LOG_DIR": str(root / "logs"), "SCRAT_STATE_DIR": str(root / "state"),
                           "SCRAT_MAP": str(root / "map.toml"),
                           "SCRAT_LOCAL_MAP": str(root / "local.toml")})
        self.old_root, judge.ROOT = judge.ROOT, self.repo
        self.server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{self.server.server_port}"
        self.env = {judge_channel.URL: url, judge_channel.KEY: "sk-ant-test", "LANGFUSE_LOCAL_URL": url,
                    "LANGFUSE_LOCAL_PUBLIC_KEY": "pk-lf-test", "LANGFUSE_LOCAL_SECRET_KEY": "sk-lf-test"}
        Fake.calls, Fake.page_answer = [], PAGE_OK
        self.log([("read", {"repo": "memory", "path": "acme/box.md", "version": self.versions[2]}),
                  ("verdict", {"repo": "memory", "path": "acme/box.md", "version": self.versions[2], "verdict": "ok",
                               "by": "agent", "reason": ""}),
                  ("verdict", {"repo": "d-docs", "path": "ref/a.md", "version": self.page, "verdict": "stale",
                               "by": "agent", "reason": "the port moved"}),
                  ("verdict", {"repo": "memory", "path": "acme/box.md", "version": self.versions[2],
                               "verdict": "unused", "by": "agent", "reason": ""})])

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        judge.ROOT = self.old_root
        for key, value in self.saved.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)
        self.tmp.cleanup()

    def log(self, events):
        folder = self.root / "logs" / "dev1"
        folder.mkdir(parents=True, exist_ok=True)
        today = date.today().isoformat()
        with open(folder / f"{today[:7]}.jsonl", "a") as out:
            for n, (event, fields) in enumerate(events):
                out.write(json.dumps({"time": f"{today}T10:0{n}:00+07:00", "device": "dev1", "session": "s1",
                                      "project": "p", "event": event, **fields}) + "\n")

    def api(self, env=None):
        return judge_channel.AnthropicApi(self.setup, self.env if env is None else env)

    def rows(self):
        return [json.loads(line) for f in (self.root / "quality").rglob("*.jsonl")
                for line in f.read_text().splitlines()]

    def texts(self, repo, path, version):
        item = {"repo": repo, "path": path, "version": version}
        return item, judge.item_texts(item, self.cfg, judge.freshness.Repos(self.cfg))

    def test_candidates_from_verdicts_and_history(self):
        gate = self.root / "gate.toml"
        out = judge.candidates(self.cfg, gate)
        self.assertIn("4 new candidates", out)                              # 2 verdicts, 2 old versions
        items = tomllib.loads(gate.read_text())["item"]
        sources = {(i["path"], i["version"]): i["source"] for i in items}
        self.assertTrue(sources[("acme/box.md", self.versions[2])].startswith("agent verdict ok"))
        self.assertIn("agent verdict stale", sources[("ref/a.md", self.page)])
        self.assertTrue(sources[("acme/box.md", self.versions[0])].startswith("old version of"))
        self.assertEqual({i["label"] for i in items}, {""})
        self.assertIn(f"diff {self.versions[0]} {self.versions[2]}", next(i["later"] for i in items
                                                                           if i["version"] == self.versions[0]))
        self.assertIn("0 new candidates", judge.candidates(self.cfg, gate))   # a second run adds nothing

    def test_prompts_and_request(self):
        item, (old, today, linked) = self.texts("memory", "acme/box.md", self.versions[0])
        found = judge.replaced_lines(old, today)
        self.assertEqual(found, [("Port 22.", "Port 2222.")])
        text = judge.pairs_prompt(item, found)
        self.assertIn("1. before: Port 22.\n   after: Port 2222.", text)
        page, (old, today, linked) = self.texts("d-docs", "ref/a.md", self.page)
        self.assertEqual([label for label, _ in linked], ["d-docs:ref/b.md"])
        self.assertIn("The page has no later change.", judge.pages_prompt(page, old, False, linked))
        self.assertIn("# Linked page d-docs:ref/b.md, today", judge.pages_prompt(page, old, False, linked))
        self.assertIn("The page is gone today.", judge.pages_prompt(page, old, True, linked))
        self.assertIsNone(judge.item_texts({**item, "version": "0123456789ab"}, self.cfg,
                                           judge.freshness.Repos(self.cfg)))
        with self.assertRaises(SystemExit):
            self.api({}).ask(judge.SYSTEM_CHANGES, judge.PAIR_SCHEMA, text)  # a credential name, but no key
        data = self.api().ask(judge.SYSTEM_CHANGES, judge.PAIR_SCHEMA, text)
        self.assertEqual((data["verdict"], data["pair"]), ("stale", 1))
        _, path, body, headers = model_calls()[-1]
        self.assertEqual((path, body["model"], body["system"]), ("/v1/messages", "claude-haiku-5-5",
                                                                 judge.SYSTEM_CHANGES))
        self.assertEqual(body["output_config"], {"effort": "medium", "format": {"type": "json_schema",
                                                                                "schema": judge.PAIR_SCHEMA}})
        self.assertNotIn("temperature", body)
        self.assertEqual({k.lower(): v for k, v in headers.items()}["authorization"], "Bearer sk-ant-test")

    def test_rule_and_quote_check(self):
        api = self.api().ask
        item, texts = self.texts("memory", "acme/box.md", self.versions[2])  # today, no links
        self.assertEqual(judge.judge_one(item, texts, api)[::2], ("ok", "rule"))
        item, texts = self.texts("memory", "acme/box.md", self.versions[1])  # one line added later
        self.assertEqual(judge.judge_one(item, texts, api)[::2], ("ok", "rule"))
        self.assertEqual(model_calls(), [])                                  # the rule needs no model and no key
        page, texts = self.texts("d-docs", "ref/a.md", self.page)
        Fake.page_answer = {"verdict": "stale", "fact": "The port is 22 on the box.", "source": "The port is 2222.",
                            "reason": "port 22 now 2222"}                    # a fact that the page does not have
        verdict, why, by = judge.judge_one(page, texts, api)
        self.assertEqual((verdict, by), ("ok", "model"))
        self.assertIn("no quoted evidence", why)
        Fake.page_answer = {**Fake.page_answer, "fact": "See b for the port 22 rule."}
        self.assertEqual(judge.judge_one(page, texts, api)[0], "stale")      # both quotes are in the texts

    def labeled_gate(self):
        """A gate file with 10 ok and 10 stale items, from two items."""
        gate = self.root / "gate.toml"
        judge.candidates(self.cfg, gate)
        items = tomllib.loads(gate.read_text())["item"]
        old = next(i for i in items if i["version"] == self.versions[0])
        labeled = []
        for n in range(10):
            labeled += [{**items[0], "id": f"ok{n}", "label": "ok"}, {**old, "id": f"st{n}", "label": "stale"}]
        gate.write_text("\n".join(judge.toml_item(i) for i in labeled))
        return gate

    def test_gate_then_sample(self):
        gate = self.root / "gate.toml"
        judge.candidates(self.cfg, gate)
        with self.assertRaises(SystemExit):
            judge.run_gate(self.cfg, self.env, gate)                         # no labels yet
        gate = self.labeled_gate()
        out = judge.run_gate(self.cfg, self.env, gate)
        self.assertIn("Right on 10 of 10 ok items and 10 of 10 stale or wrong items: passed.", out)
        self.assertIn("The rule decided 10 of 20.", out)
        self.assertEqual(len(model_calls()), 10)                             # only the stale half needs the model
        self.assertTrue(judge.gate_passed(self.setup))
        self.assertFalse(judge.gate_passed(replace(self.setup, model="other")))
        self.assertFalse(judge.gate_passed(replace(self.setup, channel=judge_channel.CLI)))   # one gate a channel
        self.assertFalse(judge.gate_passed(replace(self.setup, effort="high")))               # another prompt
        out = judge.run_sample(self.cfg, self.env)                          # no session in Langfuse yet
        self.assertIn("The judge agrees with the agents on 1 of 2 verdicts; the rule decided 1.", out)
        self.assertIn("the number counts", out)
        self.assertIn("no score", out)
        trace_export.save_state({"dev1:s1": "x"})
        out = judge.run_sample(self.cfg, self.env, dry_run=False)
        self.assertIn("Langfuse: 4 scores", out)
        scores = [s for c in Fake.calls if c[1] == "/api/public/scores" for s in c[2]]
        log = f"dev1/{date.today().isoformat()[:7]}.jsonl"
        agree = {s["value"]: s["observationId"] for s in scores if s["name"] == "judge_agrees"}
        self.assertEqual(agree[1], trace_export.hex_id(f"row:dev1:{log}:1", 16))      # box.md: on its read
        self.assertEqual(agree[0], trace_export.hex_id(f"row:dev1:{log}:3", 16))      # a.md, never read: its verdict
        self.assertEqual(sorted((s["name"], s["value"]) for s in scores),
                         [("judge", "ok"), ("judge", "ok"), ("judge_agrees", 0), ("judge_agrees", 1)])
        rows = self.rows()
        self.assertEqual([r["event"] for r in rows], ["judge-gate", "judge-run", "judge-run"])
        self.assertEqual({r["channel"] for r in rows}, {"claude-api"})
        self.assertNotIn("Port", json.dumps(rows))                           # no text in the quality log


    def test_off(self):
        cfg = {k: v for k, v in self.cfg.items() if k != "judge"}            # no [judge] table: off
        gate = self.labeled_gate()
        self.assertEqual(judge.run_gate(cfg, self.env, gate), judge_channel.OFF_TEXT)
        self.assertEqual(judge.run_sample(cfg, self.env), judge_channel.OFF_TEXT)
        self.assertEqual(judge.run_sample(self.cfg, self.env, channel="off"), judge_channel.OFF_TEXT)   # the flag
        self.assertEqual(judge.run_sample(self.cfg, {**self.env, judge_channel.ENV: "off"}), judge_channel.OFF_TEXT)
        self.assertEqual((model_calls(), self.rows()), ([], []))            # no call, no quality log row
        self.assertIn("new candidates in gate.toml", judge.candidates(cfg, gate))   # candidates need no model
        self.assertEqual(model_calls(), [])

    def test_api_key_from_the_sdk(self):
        api = judge_channel.AnthropicApi(replace(self.setup, credential=""),
                                         {judge_channel.URL: self.env[judge_channel.URL]})
        saved = os.environ.get("ANTHROPIC_API_KEY")
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-env"                       # no credential name: the SDK finds it
        try:
            data = api.ask(judge.SYSTEM_CHANGES, judge.PAIR_SCHEMA, "1. before: Port 22.\n   after: Port 2222.")
        finally:
            os.environ.pop("ANTHROPIC_API_KEY") if saved is None else os.environ.__setitem__("ANTHROPIC_API_KEY", saved)
        self.assertEqual(data["verdict"], "stale")
        headers = {k.lower(): v for k, v in model_calls()[-1][3].items()}
        self.assertIn("sk-ant-env", headers.get("x-api-key", "") + headers.get("authorization", ""))

    @unittest.skipIf(os.name == "nt", "the fake claude command is a script with a shebang line")
    def test_claude_cli_channel(self):
        fake = self.root / "claude"
        fake.write_text(f"#!{sys.executable}\n" + FAKE_CLAUDE)
        fake.chmod(0o755)
        env = {judge_channel.CLAUDE_BIN: str(fake)}                          # no key: the Claude Code login
        out = judge.run_gate(self.cfg, env, self.labeled_gate(), channel="claude-cli")
        self.assertIn("# Judge gate: claude-cli, claude-haiku-5-5, prompt judge-v2-", out)
        self.assertIn("10 of 10 stale or wrong items: passed.", out)
        self.assertEqual(model_calls(), [])                                  # no call to the Messages API
        calls = [json.loads(line) for line in (self.root / "claude.calls").read_text().splitlines()]
        self.assertEqual(len(calls), 10)                                     # only the stale half needs the model
        args = calls[0]["args"]

        def flag(name):
            return args[args.index(name) + 1]

        self.assertEqual((args[0], flag("--model"), flag("--effort"), flag("--output-format"), flag("--tools"),
                          flag("--setting-sources")), ("-p", "claude-haiku-5-5", "medium", "json", "", ""))
        self.assertEqual(json.loads(flag("--settings")), {"disableAllHooks": True})   # none of our hooks run
        self.assertEqual((flag("--system-prompt"), json.loads(flag("--json-schema"))),
                         (judge.SYSTEM_CHANGES, judge.PAIR_SCHEMA))
        self.assertIn("--no-session-persistence", args)
        self.assertNotIn("--bare", args)                                     # --bare never reads the login
        self.assertIn("1. before: Port 22.", calls[0]["stdin"])              # the note text goes on stdin
        self.assertEqual([r["channel"] for r in self.rows()], ["claude-cli"])
        self.assertTrue(judge.gate_passed(replace(self.setup, channel=judge_channel.CLI)))
        self.assertFalse(judge.gate_passed(self.setup))                     # claude-api has no gate run here

if __name__ == "__main__":
    unittest.main(verbosity=2)
