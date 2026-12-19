"""Tests of the Langfuse clean-up (the memory quality loop): the window of the export, trace clean against a fake
local server, the prune list, the rebuild confirmation and the MinIO rule. No Docker, no network.
Run with `python -m unittest tests.test_trace_admin`."""
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest

HERE = Path(__file__).resolve().parent
from scrat import trace_admin
from scrat import trace_export

NOW = datetime(2027, 7, 1, tzinfo=timezone.utc)
OLD = "2026-12-16T10:00:00+07:00"                     # 196 days before NOW: outside the window
NEW = "2027-06-20T10:00:00+07:00"                     # inside the window


class Fake(BaseHTTPRequestHandler):
    calls = []

    def do_GET(self):
        Fake.calls.append(("GET", self.path, None))
        self.answer({"status": "OK"})

    def do_DELETE(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Fake.calls.append(("DELETE", self.path, body))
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


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.old = {k: os.environ.get(k) for k in ("SCRAT_LOG_DIR", "SCRAT_STATE_DIR")}
        os.environ.update({"SCRAT_LOG_DIR": str(self.base / "logs"),
                           "SCRAT_STATE_DIR": str(self.base / "state")})

    def tearDown(self):
        for key, value in self.old.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)
        self.tmp.cleanup()


class WindowTest(Temp):
    def test_export_sends_no_session_older_than_the_window(self):
        rows = [{"time": OLD, "device": "dev1", "session": "aaaaaaaaaaaa", "project": "p", "event": "start"},
                {"time": NEW, "device": "dev1", "session": "bbbbbbbbbbbb", "project": "p", "event": "start"}]
        (self.base / "logs" / "dev1").mkdir(parents=True)
        (self.base / "logs" / "dev1" / "2026-12.jsonl").write_text(json.dumps(rows[0]) + "\n")
        (self.base / "logs" / "dev1" / "2027-06.jsonl").write_text(json.dumps(rows[1]) + "\n")
        out = trace_export.run(dry_run=True, env={}, now=NOW)
        self.assertIn("1 of 2 sessions to send", out)
        self.assertIn("1 older than the window (180 days): not sent.", out)


class CleanTest(Temp):
    def setUp(self):
        super().setUp()
        trace_export.save_state({"dev1:aaaaaaaaaaaa": OLD, "pc2:bbbbbbbbbbbb": NEW, "dev1:broken": "no time"})
        self.server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.env = {"LANGFUSE_LOCAL_URL": f"http://127.0.0.1:{self.server.server_port}",
                    "LANGFUSE_LOCAL_PUBLIC_KEY": "pk-lf-test", "LANGFUSE_LOCAL_SECRET_KEY": "sk-lf-test"}
        Fake.calls = []

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def test_plan_needs_no_keys_and_apply_deletes_by_id(self):
        plan = trace_admin.clean(env={}, now=NOW)
        self.assertIn("1 of 3 exported sessions have their last row before 2027-01-02", plan)
        self.assertIn("- dev1:aaaaaaaaaaaa (last row 2026-12-16)", plan)
        self.assertIn("Plan only", plan)
        self.assertEqual(Fake.calls, [])
        with self.assertRaises(SystemExit):
            trace_admin.clean(apply=True, env={}, now=NOW)                    # no keys
        out = trace_admin.clean(apply=True, env=self.env, now=NOW)
        self.assertIn("Deleted 1 traces", out)
        self.assertNotIn("sk-lf-test", out)
        self.assertEqual(Fake.calls, [("GET", "/api/public/health", None), ("DELETE", "/api/public/traces",
                                      {"traceIds": [trace_export.trace_id("dev1", "aaaaaaaaaaaa")]})])
        self.assertEqual(set(trace_export.load_state()), {"pc2:bbbbbbbbbbbb", "dev1:broken"})
        self.assertIn("Nothing to delete.", trace_admin.clean(apply=True, env=self.env, now=NOW))

    def test_batches_of_100(self):
        trace_export.save_state({f"dev1:{n:012x}": OLD for n in range(150)})
        trace_admin.clean(apply=True, env=self.env, now=NOW)
        sizes = [len(c[2]["traceIds"]) for c in Fake.calls if c[0] == "DELETE"]
        self.assertEqual(sizes, [100, 50])
        self.assertEqual(trace_export.load_state(), {})


class PruneTest(unittest.TestCase):
    def test_only_old_tags_of_the_stack_own_repos(self):
        current = ["docker.langfuse.com/langfuse/langfuse:4.99.0", "docker.langfuse.com/langfuse/langfuse-worker:4.99.0",
                   "docker.io/clickhouse/clickhouse-server:26.3.62.3", "cgr.dev/chainguard/minio",
                   "docker.io/postgres:17", "docker.io/redis:7"]
        images = ["docker.langfuse.com/langfuse/langfuse:4.99.0", "docker.langfuse.com/langfuse/langfuse:4.98.0",
                  "docker.langfuse.com/langfuse/langfuse-worker:4.98.0", "clickhouse/clickhouse-server:26.3.62.3",
                  "clickhouse/clickhouse-server:25.8", "cgr.dev/chainguard/minio:latest", "postgres:16", "redis:6",
                  "pgvector/pgvector:0.8.1-pg16", "<none>:<none>", ""]
        self.assertEqual(trace_admin.prune_candidates(images, current),
                         ["clickhouse/clickhouse-server:25.8", "docker.langfuse.com/langfuse/langfuse-worker:4.98.0",
                          "docker.langfuse.com/langfuse/langfuse:4.98.0"])
        self.assertIn("nothing to remove", trace_admin.prune_plan([]))
        self.assertIn("Plan only", trace_admin.prune_plan(["a:1"]))


class RebuildTest(unittest.TestCase):
    def test_asks_the_owner_in_a_terminal(self):
        with self.assertRaises(SystemExit):
            trace_admin.confirm(lambda _: "agent-trace", tty=False)
        with self.assertRaises(SystemExit):
            trace_admin.confirm(lambda _: "yes", tty=True)
        trace_admin.confirm(lambda _: " agent-trace\n", tty=True)


class LifecycleTest(unittest.TestCase):
    def test_raw_events_expire_after_30_days(self):
        rule = trace_admin.LIFECYCLE["Rules"][0]
        self.assertEqual((rule["Filter"]["Prefix"], rule["Expiration"]["Days"], rule["Status"]),
                         ("events/", 30, "Enabled"))
        self.assertNotIn("MINIO_ROOT_PASSWORD=", trace_admin.MINIO_IMPORT)     # read from the container environment


if __name__ == "__main__":
    unittest.main(verbosity=2)
