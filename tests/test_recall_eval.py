"""Tests of the search tests (the memory quality loop): the case file checks, the numbers, the results row, the
experiment spans, one send to a fake local Langfuse, and the run part of trace clean. No Docker, no network.
Run with `python -m unittest tests.test_recall_eval`."""
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest

HERE = Path(__file__).resolve().parent
from scrat import recall_eval
from scrat import trace_admin

NOW = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)
CASES = """
[[case]]
id = "prod-box"
project = "github.com/o/portal"
request = "read the logs on the prod box"
must = ["acme/prod.md"]
good = ["acme/architecture.md"]
added = 2026-12-18

[[case]]
id = "results"
project = "github.com/o/portal"
request = "where are the results stored"
must = ["acme/results.md", "acme/architecture.md"]
added = 2026-12-18

[[case]]
id = "old-case"
project = "github.com/o/portal"
request = "a retired request"
must = ["acme/gone.md"]
added = 2026-11-01
retired = 2026-12-01
"""
ANSWER = {"basic_memory": "1.1.0", "first_ms": 1100.0, "cases": [
    {"id": "prod-box", "paths": ["acme/prod.md", "acme/architecture.md"], "ms": 30.0},
    {"id": "results", "paths": ["tasks/x.md", "acme/architecture.md", "a.md", "b.md", "c.md", "acme/results.md"],
     "ms": 50.0}]}


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        for note in ("acme/prod.md", "acme/results.md", "acme/architecture.md"):
            (self.base / "knowledge" / note).parent.mkdir(parents=True, exist_ok=True)
            (self.base / "knowledge" / note).write_text("# note\n")
        (self.base / "cases.toml").write_text(CASES)
        self.saved = {k: getattr(recall_eval, k) for k in ("NOTES", "CASES_FILE", "RESULTS_FILE")}
        recall_eval.NOTES, recall_eval.CASES_FILE = self.base / "knowledge", self.base / "cases.toml"
        recall_eval.RESULTS_FILE = self.base / "results.md"
        self.env_old = os.environ.get("SCRAT_STATE_DIR")
        os.environ["SCRAT_STATE_DIR"] = str(self.base / "state")

    def tearDown(self):
        for key, value in self.saved.items():
            setattr(recall_eval, key, value)
        os.environ.pop("SCRAT_STATE_DIR", None) if self.env_old is None else \
            os.environ.__setitem__("SCRAT_STATE_DIR", self.env_old)
        self.tmp.cleanup()


class CasesTest(Temp):
    def test_active_cases_and_checks(self):
        active, everything = recall_eval.load_cases(today=date(2026, 12, 18))
        self.assertEqual([c["id"] for c in active], ["prod-box", "results"])
        self.assertEqual(len(everything), 3)
        bad = CASES.replace('id = "results"', 'id = "prod-box"').replace('must = ["acme/prod.md"]',
                                                                       'must = ["acme/missing.md"]')
        (self.base / "cases.toml").write_text(bad + '\n[[case]]\nid = "Bad Id"\nrequest = ""\nmust = []\nadded = "x"\n')
        with self.assertRaises(SystemExit) as error:
            recall_eval.load_cases(today=date(2026, 12, 18))
        text = str(error.exception)
        for part in ("the id is used twice", "acme/missing.md is not in knowledge/", "the id is lower-case",
                     "no request", "must is a list", "added is a date"):
            self.assertIn(part, text)

    def test_the_runner_gets_requests_only(self):
        active, _ = recall_eval.load_cases(today=date(2026, 12, 18))
        first = recall_eval.script(active).splitlines()[0]
        space = {}
        exec(first, space)
        self.assertEqual(space["CASES"], [{"id": "prod-box", "request": "read the logs on the prod box"},
                                          {"id": "results", "request": "where are the results stored"}])
        self.assertNotIn("acme/prod.md", first)


class NumbersTest(Temp):
    def test_recall_rank_and_summary(self):
        active, _ = recall_eval.load_cases(today=date(2026, 12, 18))
        rows = recall_eval.measure(active, ANSWER)
        self.assertEqual((rows[0]["recall_at_5"], rows[0]["reciprocal_rank"], rows[0]["rank"]), (1.0, 1.0, 1))
        self.assertEqual((rows[1]["recall_at_5"], rows[1]["reciprocal_rank"], rows[1]["missed"]),
                         (0.5, 0.5, ["acme/results.md"]))
        total = recall_eval.summary(rows)
        self.assertEqual((total["cases"], total["recall_at_5"], total["mrr"], total["median_ms"], total["p95_ms"]),
                         (2, 0.75, 0.75, 40.0, 50.0))
        self.assertEqual(recall_eval.percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 0.95), 10)
        text = recall_eval.report("run", total, rows, ANSWER)
        self.assertIn("- results: recall@5 0.5, rank 2", text)
        self.assertIn("missed: acme/results.md", text)

    def test_results_row(self):
        total = {"cases": 2, "recall_at_5": 0.75, "mrr": 0.75, "median_ms": 40.0, "p95_ms": 50.0}
        recall_eval.record("2026-12-18", "abc1234", ANSWER, total, "first | run")
        recall_eval.record("2026-12-19", "def5678+local", ANSWER, total, "")
        text = recall_eval.RESULTS_FILE.read_text()
        self.assertTrue(text.startswith("# Search test results"))
        self.assertIn("| 2026-12-18 | abc1234 | 1.1.0 | 2 | 0.75 | 0.75 | 40.0 / 50.0 ms | 1100.0 ms | first / run |",
                      text)
        self.assertEqual(text.count("| 2026-12-"), 2)

    def test_a_fake_runner(self):
        answer = json.dumps(ANSWER)
        code = f"import sys; sys.stdin.read(); print('log line'); print('EVAL-RESULT ' + {answer!r})"
        cmd = [sys.executable, "-c", code]
        out = recall_eval.run(cmd, dry_run=True, now=NOW)
        self.assertRegex(out, r"# Search tests: \d{4}-\d\d-\d\d \d\d:\d\d knowledge@")    # the time keeps runs apart
        self.assertIn("2 cases: recall@5 0.75, MRR 0.75", out)
        self.assertIn("Dry run", out)
        self.assertFalse(recall_eval.RESULTS_FILE.exists())
        out = recall_eval.run(cmd, note="test", env={}, now=NOW)
        self.assertIn("One row added", out)
        self.assertIn("Langfuse: not sent (no keys)", out)
        with self.assertRaises(SystemExit):
            recall_eval.run([sys.executable, "-c", "import sys; sys.stdin.read(); sys.exit(3)"], now=NOW)


class Fake(BaseHTTPRequestHandler):
    calls = []

    def body(self):
        size = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(size)) if size else None

    def do_GET(self):
        Fake.calls.append(("GET", self.path, None))
        if self.path.startswith("/api/public/projects"):
            self.answer({"data": [{"id": "context-trace"}]})
        elif self.path.startswith("/api/public/health"):
            self.answer({"status": "OK"})
        else:
            self.answer({"data": []})

    def do_POST(self):
        body = self.body()
        Fake.calls.append(("POST", self.path, body))
        if self.path == "/api/public/datasets":
            self.answer({"id": "ds-1", "name": body["name"]})
        elif self.path == "/api/public/score-configs":
            self.answer({"id": f"cfg-{body['name']}"})
        elif self.path == "/api/public/scores":
            self.answer({"accepted": len(body), "rejected": 0})
        else:
            self.answer({})

    def do_DELETE(self):
        Fake.calls.append(("DELETE", self.path, self.body()))
        self.answer({"message": "Traces deleted"})

    def answer(self, data):
        text = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)

    def log_message(self, *args):
        pass


class SendTest(Temp):
    def setUp(self):
        super().setUp()
        self.server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.env = {"LANGFUSE_LOCAL_URL": f"http://127.0.0.1:{self.server.server_port}",
                    "LANGFUSE_LOCAL_PUBLIC_KEY": "pk-lf-test", "LANGFUSE_LOCAL_SECRET_KEY": "sk-lf-test"}
        Fake.calls = []

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def test_experiment_spans_scores_and_state(self):
        active, everything = recall_eval.load_cases(today=date(2026, 12, 18))
        rows = recall_eval.measure(active, ANSWER)
        out = recall_eval.send(self.env, "2026-12-18 knowledge@abc", active, everything, rows, {"note": ""}, NOW)
        self.assertIn("2 traces, 6 scores.", out)
        self.assertNotIn("sk-lf-test", out)
        items = [c[2] for c in Fake.calls if c[1] == "/api/public/dataset-items"]
        self.assertEqual([(i["id"], i["status"]) for i in items],
                         [("prod-box", "ACTIVE"), ("results", "ACTIVE"), ("old-case", "ARCHIVED")])
        otel = next(c[2] for c in Fake.calls if c[1] == "/api/public/otel/v1/traces")
        spans = otel["resourceSpans"][0]["scopeSpans"][0]["spans"]
        self.assertEqual([s["name"] for s in spans], ["experiment-item-run", "experiment-item-task"] * 2)
        attrs = {a["key"]: a["value"] for a in spans[1]["attributes"]}
        exp = recall_eval.experiment_id("context-trace", "ds-1", "2026-12-18 knowledge@abc")
        self.assertEqual(attrs["langfuse.experiment.id"], {"stringValue": exp})
        self.assertEqual(attrs["langfuse.experiment.dataset.id"], {"stringValue": "ds-1"})
        self.assertEqual(attrs["langfuse.experiment.item.id"], {"stringValue": "prod-box"})
        self.assertEqual(attrs["langfuse.experiment.item.root_observation_id"], {"stringValue": spans[1]["spanId"]})
        self.assertEqual(spans[1]["parentSpanId"], spans[0]["spanId"])
        scores = next(c[2] for c in Fake.calls if c[1] == "/api/public/scores")
        self.assertEqual({s["observationId"] for s in scores[:3]}, {spans[1]["spanId"]})
        self.assertEqual({s["configId"] for s in scores}, {"cfg-recall_at_5", "cfg-reciprocal_rank", "cfg-search_ms"})
        self.assertEqual(len(recall_eval.load_runs()["2026-12-18 knowledge@abc"]["traces"]), 2)
        self.assertNotIn("# note", json.dumps(otel))                          # no note text goes out

    def test_clean_keeps_the_last_26_runs(self):
        recall_eval.save_runs({f"run {n:02d}": {"time": f"2026-12-{n % 28 + 1:02d}T{n % 24:02d}:00:00+00:00",
                                                "traces": [f"t{n}a", f"t{n}b"]} for n in range(28)})
        plan = trace_admin.clean(env={}, now=NOW)
        self.assertIn("2 of 28 search test runs are older than the last 26.", plan)
        self.assertIn("Plan only", plan)
        out = trace_admin.clean(apply=True, env=self.env, now=NOW)
        self.assertIn("Deleted 4 traces", out)
        deleted = [i for c in Fake.calls if c[0] == "DELETE" for i in c[2]["traceIds"]]
        self.assertEqual(sorted(deleted), ["t0a", "t0b", "t1a", "t1b"])
        self.assertEqual(len(recall_eval.load_runs()), 26)


if __name__ == "__main__":
    unittest.main(verbosity=2)
