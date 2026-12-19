"""Tests of the Langfuse export of the context trace: the mapping, the address guard, and one export to a
fake local server (no Docker, no network). Run with `python -m unittest tests.test_trace_export`."""
import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest

HERE = Path(__file__).resolve().parent
from scrat import trace_export

T = "2026-12-16T10:00:0{}+07:00"


def row(event, second=0, session="abc123def456", **fields):
    return {"time": T.format(second), "device": "dev1", "session": session, "project": "github.com/o/app",
            "event": event, **fields}


ROWS = [row("start", 0, notes=["acme/architecture.md"], versions={"acme/architecture.md": "v1"}, ms=90),
        row("read", 1, repo="memory", path="acme/architecture.md", version="v1", via="bm", tool="bm_read"),
        row("search", 2, paths=["a.md"], versions=["v2"], query_hash="h", query_chars=12),
        row("verdict", 3, repo="memory", path="acme/architecture.md", version="v1", verdict="ok", by="agent",
            reason=""),
        row("verdict", 3, repo="app-docs", path="reference/x.md", version="v3", verdict="wrong", by="owner",
            reason="the route moved"),
        row("verdict", 4, repo=None, path=None, version=None, verdict="missing", by="agent", reason="cert renewal")]


class BuildTest(unittest.TestCase):
    def test_one_trace_with_reads_and_scores(self):
        items = [(f"dev1/2026-12.jsonl:{i}", r) for i, r in enumerate(ROWS, 1)]
        spans, scores = trace_export.build("dev1", "abc123def456", items)
        self.assertEqual(len({s["traceId"] for s in spans}), 1)
        self.assertEqual(len(spans[0]["traceId"]), 32)
        root, children = spans[0], spans[1:]
        self.assertEqual(root["name"], "session")
        self.assertTrue(all(len(s["spanId"]) == 16 and s["parentSpanId"] == root["spanId"] for s in children))
        self.assertEqual([s["name"] for s in children],
                         ["start", "read acme/architecture.md", "search", "verdict ok acme/architecture.md",
                          "verdict wrong app-docs:reference/x.md", "verdict missing cert renewal"])
        attrs = {a["key"]: a["value"] for a in root["attributes"]}
        self.assertEqual(attrs["session.id"], {"stringValue": "abc123def456"})
        self.assertEqual(attrs["langfuse.trace.name"], {"stringValue": "github.com/o/app"})
        self.assertIn("1 reads, 1 searches, verdicts: 1 missing, 1 ok, 1 wrong", attrs["langfuse.trace.output"]["stringValue"])
        self.assertEqual(attrs["langfuse.observation.input"]["stringValue"],                 # the messages view
                         "Project github.com/o/app on dev1.\nStart context: acme/architecture.md.")
        told = attrs["langfuse.observation.output"]["stringValue"].splitlines()
        self.assertEqual(told[1:], ["- acme/architecture.md: ok", "- app-docs:reference/x.md: wrong (the route moved)",
                                    "- missing: cert renewal"])
        wrong = {a["key"]: a["value"] for a in children[4]["attributes"]}
        self.assertEqual(wrong["langfuse.observation.level"], {"stringValue": "ERROR"})
        by_name = {}
        for score in scores:
            by_name.setdefault(score["name"], []).append(score)
        ok = [s for s in by_name["verdict"] if s["value"] == "ok"][0]
        self.assertEqual(ok["observationId"], children[1]["spanId"])         # the read that was judged
        self.assertEqual([s["value"] for s in by_name["correct"]], [1, 0])
        self.assertEqual([s["value"] for s in by_name["needed"]], [1, 1])
        search = by_name["search_hit_read"][0]                                # a.md was never read later
        self.assertEqual((search["value"], search["observationId"]), (0, children[2]["spanId"]))
        through = by_name["read_through"][0]                                  # the start note was read
        self.assertEqual((through["value"], through["metadata"]["given"], through["metadata"]["read"]), (1.0, 1, 1))
        self.assertNotIn("observationId", through)
        missing = [s for s in by_name["verdict"] if s["value"] == "missing"][0]
        self.assertNotIn("observationId", missing)
        self.assertEqual(missing["comment"], "cert renewal")
        self.assertTrue(ok["timestamp"].endswith("Z"))
        hit = list(items) + [(f"dev1/2026-12.jsonl:{len(items) + 1}",
                              row("read", 9, repo="memory", path="a.md", version="v2", via="bm"))]
        later = [s for s in trace_export.build("dev1", "abc123def456", hit)[1] if s["name"] == "search_hit_read"]
        self.assertEqual(later[0]["value"], 1)                                # a.md read after the search
        again = trace_export.build("dev1", "abc123def456", list(reversed(items)))
        self.assertEqual((spans, scores), again)                              # the same IDs each time

    def test_only_local_addresses(self):
        lan, public = "http://192.168.1.20:3100", "http://8.8.8.8"    # scan: allow (a LAN and a public address)
        for url in ("http://127.0.0.1:3100", "http://localhost:3100/", lan, "http://[::1]:3100"):
            self.assertTrue(trace_export.check_url(url).startswith("http"))
        for url in ("https://cloud.langfuse.com", public, "http://langfuse.example.com", "ftp://127.0.0.1"):
            with self.assertRaises(SystemExit):
                trace_export.check_url(url)


class Fake(BaseHTTPRequestHandler):
    calls = []

    def do_GET(self):
        Fake.calls.append(("GET", self.path, self.headers.get("Authorization"), None))
        self.answer({"status": "OK"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Fake.calls.append(("POST", self.path, self.headers.get("Authorization"), body))
        self.answer({"accepted": len(body), "rejected": 0, "errors": []} if isinstance(body, list) else {})

    def answer(self, data):
        text = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)

    def log_message(self, *args):
        pass


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        (base / "logs" / "dev1").mkdir(parents=True)
        lines = ROWS + [row("start", 5, session=trace_export.NO_SESSION), "{bad"]
        (base / "logs" / "dev1" / "2026-12.jsonl").write_text(
            "\n".join(json.dumps(r) if isinstance(r, dict) else r for r in lines) + "\n")
        self.old = {k: os.environ.get(k) for k in ("SCRAT_LOG_DIR", "SCRAT_STATE_DIR")}
        os.environ.update({"SCRAT_LOG_DIR": str(base / "logs"), "SCRAT_STATE_DIR": str(base / "state")})
        self.server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.env = {"LANGFUSE_LOCAL_URL": f"http://127.0.0.1:{self.server.server_port}",
                    "LANGFUSE_LOCAL_PUBLIC_KEY": "pk-lf-test", "LANGFUSE_LOCAL_SECRET_KEY": "sk-lf-test"}
        Fake.calls = []

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        for key, value in self.old.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)
        self.tmp.cleanup()

    def test_export_once_then_only_new_sessions(self):
        from datetime import datetime, timedelta
        soon = datetime.fromisoformat(T.format(5))                               # 1 s after the last row
        later = soon + timedelta(hours=1)                                        # settled, inside the window
        self.assertIn("0 of 1 sessions to send: 0 observations, 0 scores. 1 still active",
                      trace_export.run(dry_run=True, env={}, now=soon))
        self.assertIn("Dry run", trace_export.run(dry_run=True, env={}, now=later))
        self.assertEqual(Fake.calls, [])
        with self.assertRaises(SystemExit):
            trace_export.run(env={}, now=later)                               # no keys
        out = trace_export.run(env=self.env, now=later)
        self.assertIn("1 of 1 sessions to send: 7 observations, 9 scores. Sent.", out)
        self.assertNotIn("sk-lf-test", out)
        methods = [(c[0], c[1]) for c in Fake.calls]
        self.assertEqual(methods, [("GET", "/api/public/health"), ("POST", "/api/public/otel/v1/traces"),
                                   ("POST", "/api/public/scores")])
        auth = base64.b64encode(b"pk-lf-test:sk-lf-test").decode()
        self.assertEqual({c[2] for c in Fake.calls[1:]}, {f"Basic {auth}"})
        otel = Fake.calls[1][3]
        spans = otel["resourceSpans"][0]["scopeSpans"][0]["spans"]
        self.assertEqual(len(spans), 7)
        self.assertNotIn(trace_export.NO_SESSION, json.dumps(otel))           # no-session rows are skipped
        self.assertEqual(trace_export.run(env=self.env, now=later), "0 of 1 sessions to send: 0 observations, "
                                                                    "0 scores. Nothing new.")
        self.assertIn("1 of 1 sessions to send", trace_export.run(send_all=True, env=self.env, now=later))
        with self.assertRaises(SystemExit):
            trace_export.run(send_all=True, env={**self.env, "LANGFUSE_LOCAL_URL": "https://cloud.langfuse.com"},
                             now=later)


if __name__ == "__main__":
    unittest.main(verbosity=2)
