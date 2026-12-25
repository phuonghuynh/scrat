"""Tests of scrat contracts. Temp checkouts of made-up repos only."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from scrat import contracts


def make_repo(folder, url, **files):
    folder.mkdir(parents=True)
    subprocess.run(["git", "-C", str(folder), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(folder), "remote", "add", "origin", f"https://github.com/{url}.git"], check=True)
    for name, data in files.items():
        (folder / f"{name}.json").write_bytes(data)
    return folder


class ContractTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.api = make_repo(self.work / "acme" / "api", "acme-inc/api", orders=b'{"a": 1}\n')
        self.agent = make_repo(self.work / "acme" / "agent", "acme-inc/agent", copy=b'{"a": 1}\r\n')
        self.cfg = {"work_root": str(self.work), "groups": {"acme": "acme"}, "contracts": {"orders": {
            "provider": "github.com/acme-inc/api", "file": "orders.json",
            "consumers": {"github.com/acme-inc/agent": "copy.json", "github.com/acme-inc/far": "x.json"}}}}

    def states(self, **options):
        return [row[3] for row in contracts.check(self.cfg, **options)]

    def test_same_old_and_missing(self):
        self.assertEqual(self.states(), ["source", "same", "not checked"])          # line ends do not count
        self.assertEqual(contracts.run(self.cfg)[1], 0)
        (self.api / "orders.json").write_bytes(b'{"a": 2}\n')
        self.assertEqual(self.states(), ["source", "old", "not checked"])
        text, code = contracts.run(self.cfg, "orders")
        self.assertEqual(code, 1)
        self.assertIn("1 to fix", text)
        (self.agent / "copy.json").unlink()
        self.assertEqual(self.states()[1], "missing")
        (self.api / "orders.json").unlink()
        self.assertEqual(self.states()[0], "missing")

    def test_a_worktree_takes_the_place_of_the_checkout(self):
        tree = make_repo(self.work / "tree", "acme-inc/api", orders=b'{"a": 3}\n')
        self.assertEqual(self.states(at=[tree])[1], "old")
        self.assertEqual(self.states()[1], "same")
        with self.assertRaisesRegex(SystemExit, "not a git checkout"):
            self.states(at=[self.work / "none"])

    def test_bad_tables_and_paths(self):
        self.assertEqual(contracts.run({})[1], 0)
        with self.assertRaisesRegex(SystemExit, "No contract x"):
            contracts.run(self.cfg, "x")
        with self.assertRaisesRegex(SystemExit, "needs provider"):
            contracts.run({"contracts": {"a": {"provider": "p"}}})
        self.cfg["contracts"]["orders"]["file"] = "../agent/copy.json"
        self.assertEqual(self.states()[0], "missing")


if __name__ == "__main__":
    unittest.main()
