"""Tests of the note search benchmark (scrat bench search) with a fake Docker: the cases, the corpus, the numbers, the
results file and the lifecycle of the stack. The real run needs Docker: `scrat bench search`."""
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from scrat import bench, repo_map
from scrat.bench import search

LINK = re.compile(r"^- Basic Memory: `bm_read` in `main`: `([^`]+)`", re.M)


class CasesTest(unittest.TestCase):
    def test_the_cases_and_the_corpus(self):
        cases = search.load_cases()
        self.assertEqual(len(cases), 20)
        notes = sorted(p.relative_to(search.CORPUS).as_posix() for p in search.CORPUS.rglob("*.md"))
        self.assertGreaterEqual(len(notes), 30)
        for case in cases:                                       # a must note is never only a good note
            self.assertFalse(set(case["must"]) & set(case.get("good", [])), case["id"])
        for note in notes:
            text = (search.CORPUS / note).read_text(encoding="utf-8")
            self.assertTrue(text.startswith(f"---\ntitle: "), note)
            self.assertIn(f"permalink: {note[:-3]}\n", text)
            for link in LINK.findall(text):                       # an index note links notes of the corpus
                self.assertTrue((search.CORPUS / link).is_file(), f"{note}: {link}")
        index = repo_map.linked_notes(search.CORPUS / "repos/github.com/acme/orders-api/index.md")
        self.assertIn("repos/github.com/acme/orders-api/rate-limits.md", index)

    def test_a_bad_case_file_names_each_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cases.toml"
            path.write_text('[[case]]\nid = "Bad Id"\nrequest = ""\nmust = ["acme/none.md"]\nadded = 2026-12-19\n'
                            '[[case]]\nid = "old"\nrequest = "x"\nmust = ["acme/glossary.md"]\nadded = 2026-12-19\n'
                            'retired = 2026-12-20\n', encoding="utf-8")
            with self.assertRaises(SystemExit) as raised:
                search.load_cases(path)
            text = str(raised.exception)
            for part in ("the id is lower-case", "no request", "no note acme/none.md in the corpus"):
                self.assertIn(part, text)
            path.write_text(path.read_text(encoding="utf-8").replace('"Bad Id"', '"ok"').replace('request = ""',
                            'request = "y"').replace("acme/none.md", "acme/deploy.md"), encoding="utf-8")
            self.assertEqual([c["id"] for c in search.load_cases(path, today=search.date(2026, 12, 21))], ["ok"])

    def test_the_runner_gets_the_requests_only(self):
        first = search.script([{"id": "a", "request": "where is x", "must": ["secret/path.md"]}]).splitlines()[0]
        self.assertIn("where is x", first)
        self.assertNotIn("secret/path.md", first)


class NumbersTest(unittest.TestCase):
    def test_measure_summary_report_and_record(self):
        cases = [{"id": "a", "must": ["x.md"]}, {"id": "b", "must": ["y.md", "z.md"]}, {"id": "c", "must": ["w.md"]}]
        answer = {"basic_memory": "1.1.0", "model": "fastembed m", "first_ms": 900.0, "cases": [
            {"id": "a", "paths": ["x.md"], "ms": 10.0},
            {"id": "b", "paths": ["q.md", "y.md", "r.md", "s.md", "t.md", "z.md"], "ms": 30.0},
            {"id": "c", "paths": ["q.md"], "ms": 20.0}]}
        rows = search.measure(cases, answer)
        self.assertEqual([(r["recall_at_5"], r["reciprocal_rank"]) for r in rows], [(1.0, 1.0), (0.5, 0.5), (0.0, 0.0)])
        total = search.summary(rows)
        self.assertEqual((total["recall_at_5"], total["mrr"], total["median_ms"], total["p95_ms"]),
                         (0.5, 0.5, 20.0, 30.0))
        meta = {"time": "2026-12-19 10:00", "kit": "0.1.0", "machine": "Linux x86_64"}
        text = search.report(total, rows, answer, meta)
        self.assertIn("1 cases with the must note first; the others:", text)
        self.assertIn("- c: recall@5 0.0, rank none; top 5: q.md; missed: w.md", text)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "results.md"
            search.record(path, total, answer, meta, "first | run")
            bench.append_row(path, "hooks", ["2026-12-19 10:05", "0.1.0", "Linux x86_64", 1, 2, "2/2", 0, 0, "1 / 2 ms", ""])
            search.record(path, total, answer, meta)
            lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "# Benchmark results")
        search_at, hooks_at = lines.index("## Note search (scrat bench search)"), lines.index("## Hook behavior (scrat bench hooks)")
        self.assertLess(search_at, hooks_at)
        self.assertEqual(lines[search_at + 4:hooks_at - 1], [
            "| 2026-12-19 10:00 | 0.1.0 | 1.1.0 | fastembed m | Linux x86_64 | 3 | 0.5 | 0.5 | 20.0 / 30.0 ms | 900.0 ms "
            "| first / run |",
            "| 2026-12-19 10:00 | 0.1.0 | 1.1.0 | fastembed m | Linux x86_64 | 3 | 0.5 | 0.5 | 20.0 / 30.0 ms | 900.0 ms "
            "|  |"])                                              # the second row goes into the note search table
        self.assertEqual(lines[-1], "| 2026-12-19 10:05 | 0.1.0 | Linux x86_64 | 1 | 2 | 2/2 | 0 | 0 | 1 / 2 ms |  |")
        self.assertEqual(lines[hooks_at + 3], "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")


class RunTest(unittest.TestCase):
    def test_the_stack_is_its_own_project_and_goes_away(self):
        calls, homes = [], []

        def run(args, **kwargs):
            calls.append(list(args))
            if "--project-directory" in args:
                homes.append(Path(args[args.index("--project-directory") + 1]))
            if args[-2:] == ["python", "-"]:
                found = [{"id": c["id"], "paths": c["must"], "ms": 5.0} for c in search.load_cases()]
                body = {"basic_memory": "1.1.0", "model": "fastembed m", "first_ms": 800.0, "cases": found}
                self.assertTrue((homes[-1] / "knowledge" / "acme" / "architecture.md").is_file())
                return subprocess.CompletedProcess(args, 0, "noise\n" + search.MARK + json.dumps(body) + "\n", "")
            return subprocess.CompletedProcess(args, 0, "", "")
        with tempfile.TemporaryDirectory() as tmp:
            results = Path(tmp) / "results.md"
            text = search.run(results, "test", run=run, which=lambda name: "/usr/bin/docker")
            self.assertIn("recall@5 1.0, MRR 1.0", text)
            self.assertIn("Each case has its must note first.", text)
            self.assertIn("## Note search", results.read_text(encoding="utf-8"))
            self.assertIn("| test |", results.read_text(encoding="utf-8"))
        self.assertTrue(all("-p" in c and c[c.index("-p") + 1] == "scrat-bench" for c in calls))
        steps = [c[c.index("scrat-bench") + 1:] for c in calls]
        self.assertEqual([s[:2] for s in steps], [["up", "-d"], ["exec", "-T"], ["exec", "-T"], ["exec", "-T"],
                                                  ["down", "-v"]])          # up, the /notes check, index, search
        self.assertFalse(homes[0].exists())                      # the temp folder is gone

    def test_a_failed_search_still_removes_the_stack(self):
        calls = []

        def run(args, **kwargs):
            calls.append(list(args))
            return subprocess.CompletedProcess(args, 1 if args[-2:] == ["python", "-"] else 0, "", "boom")
        with self.assertRaises(SystemExit):
            search.run(run=run, which=lambda name: "/usr/bin/docker")
        self.assertEqual(calls[-1][-2:], ["down", "-v"])

    def test_dry_run_and_no_docker(self):
        self.assertIn("20 cases on 33 notes", search.run(dry_run=True))
        with self.assertRaises(SystemExit):
            search.run(which=lambda name: None)


if __name__ == "__main__":
    unittest.main()
