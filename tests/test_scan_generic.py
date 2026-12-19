"""Tests of tools/scan_generic.py. Run: uv run python -m unittest discover -s tests"""
from pathlib import Path
import importlib.util
import unittest

SPEC = importlib.util.spec_from_file_location("scan_generic", Path(__file__).parents[1] / "tools" / "scan_generic.py")
scan = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scan)


def found(text):
    return list(scan.findings(Path("f.txt"), text))


class ScanTest(unittest.TestCase):
    def test_flags_a_real_address_and_email(self):
        hits = found("ssh ubuntu@10.20.30.40 uptime\nmail me: someone@company.io\n")   # scan: allow
        self.assertEqual(len(hits), 2)
        self.assertIn("IP address 10.20.30.40", hits[0])                               # scan: allow
        self.assertIn("email someone@company.io", hits[1])                             # scan: allow

    def test_allows_loopback_doc_ranges_and_tags(self):
        self.assertEqual(found("127.0.0.1 0.0.0.0 192.0.2.7 203.0.113.9 image: server:26.3.62.3 v1.2.3.4"), [])

    def test_allows_example_noreply_and_git_remotes(self):
        self.assertEqual(found("a@example.com 1+x@users.noreply.github.com git@github.com:o/r.git"), [])

    def test_allow_marker_and_non_addresses(self):
        self.assertEqual(found("10.1.2.3  # scan: allow\n999.1.1.1\n"), [])


if __name__ == "__main__":
    unittest.main()
