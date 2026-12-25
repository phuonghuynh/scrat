"""Tests of scrat.docs_home and of the [docs] rows that name a GitHub repo. Temp folders and a fake gh only."""
from datetime import date
import io
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from contextlib import redirect_stdout
from unittest import mock

from scrat import check_links, docs_home, doctor, freshness, leak_scan, monthly, repo_map

MARK = "value-of-the-second-login"


def git(path, *args):
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


def make_repo(folder, url=None):
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q")
    if url:
        git(folder, "remote", "add", "origin", f"https://github.com/{url}.git")
    return folder


class FakeGh:
    """gh and git as child processes: a clone makes the folder; `auth token` knows the given logins."""

    def __init__(self, logins=(), fail=()):
        self.logins, self.fail, self.calls = logins, fail, []

    def __call__(self, args, env=None, **options):
        self.calls.append((args, env))
        if args[:3] == ["gh", "auth", "token"]:
            known = args[-1] in self.logins
            return SimpleNamespace(returncode=0 if known else 1, stdout=MARK + "\n" if known else "", stderr="")
        if args[0] in self.fail:
            return SimpleNamespace(returncode=1, stdout="", stderr="no")
        if args[:3] == ["gh", "repo", "clone"]:
            make_repo(Path(args[4]), args[3])
        return SimpleNamespace(returncode=0, stdout="", stderr="")


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        # Two orgs: acme keeps its docs in another account, globex keeps them in its repos.
        self.raw = {"work_root": str(self.work), "groups": {"acme": "acme", "globex": "globex", "old": "skip"},
                    "orgs": {"acme": {"docs": "jane-docs"}, "globex": {}}}

    def cfg(self, **more):
        return repo_map.docs_rows({**self.raw, **more})

    def project(self, folder, cfg=None):
        return repo_map.find_project(folder, cfg or self.cfg(), {})


class RowsTest(Base):
    def test_old_and_new_rows(self):
        cfg = self.cfg(docs={"app-docs": "acme/app/docs", "api": {"path": "globex/api", "repo": "globex-inc/api"},
                             "bad": {"repo": "a/b"}, "empty": ""})
        self.assertEqual(cfg["docs"], {"app-docs": "acme/app/docs", "api": "globex/api"})
        self.assertEqual(cfg["docs_repos"], {"api": "globex-inc/api"})
        self.assertEqual(repo_map.docs_repo(cfg, "api", "jane"), "globex-inc/api")
        self.assertEqual(repo_map.docs_repo(cfg, "app-docs", "jane"), "jane/app-docs")

    def test_no_docs_table(self):
        self.assertEqual(repo_map.docs_rows({"orgs": {}}), {"orgs": {}})

    def test_load_maps_and_a_second_merge(self):
        shared, local = self.work / "s.toml", self.work / "l.toml"
        shared.write_text('[docs]\n"a-docs" = "acme/a/docs"\n', encoding="utf-8")
        local.write_text('[docs]\n"b" = { path = "globex/b", repo = "globex-inc/b" }\n', encoding="utf-8")
        with mock.patch.object(repo_map, "MAP", shared), mock.patch.object(repo_map, "LOCAL_MAP", local):
            merged, own = repo_map.load_maps()
        for cfg in (merged, repo_map.merge(merged, own)):
            self.assertEqual(cfg["docs"], {"a-docs": "acme/a/docs", "b": "globex/b"})
            self.assertEqual(cfg["docs_repos"], {"b": "globex-inc/b"})

    def test_two_orgs_with_the_same_docs_repo_name(self):
        cfg = self.cfg(docs={"docs": {"path": "acme/docs", "repo": "acme-inc/docs"},
                             "globex-docs": {"path": "globex/docs", "repo": "globex-inc/docs"}})
        self.assertEqual(repo_map.docs_key(cfg, "Globex-Inc", "docs"), "globex-docs")
        self.assertEqual(repo_map.docs_key(cfg, "acme-inc", "docs"), "docs")
        self.assertIsNone(repo_map.docs_key(cfg, "other", "docs"))
        for org, page in (("acme", "a.md"), ("globex", "g.md")):
            (self.work / org / "docs").mkdir(parents=True)
            (self.work / org / "docs" / page).write_text("x", encoding="utf-8")
        note = self.work / "note.md"
        note.write_text("[g](https://github.com/globex-inc/docs/blob/HEAD/g.md)\n"
                        "[bad](https://github.com/globex-inc/docs/blob/HEAD/a.md)\n"
                        "[other](https://github.com/other/docs/blob/HEAD/none.md)\n", encoding="utf-8")
        with mock.patch.object(repo_map, "load_maps", lambda: (cfg, {})), mock.patch.object(check_links, "_repos", None):
            found = check_links.bad_links(str(note))
            self.assertTrue(Path(check_links.repos()[found[0][3]]).is_dir())       # freshness reads it by this key
        self.assertEqual([(line, kind) for line, _, kind, _ in found], [(2, "github")])
        repos = freshness.Repos(cfg)
        self.assertEqual([key for _, key, _ in freshness.note_roots("x.md", note.read_text(encoding="utf-8"), repos)[1]],
                         ["globex-docs", "globex-docs"])

    def test_the_on_hold_issues_come_from_the_repo_of_the_row(self):
        asked = []
        cfg = self.cfg(docs={"app-docs": {"path": "acme/app/docs", "repo": "jane-docs/app-docs"}})
        with mock.patch.dict(os.environ, {"SCRAT_STATE_DIR": str(self.work / "state")}):
            monthly.refresh(cfg, "acme", "jane", {"jane"}, lambda args: asked.append(args[3]) or "[]")
        self.assertEqual(asked, ["jane-docs/app-docs"])

    def test_leak_scan_knows_the_new_names(self):
        cfg = self.cfg(docs={"a": {"path": "acme/a", "repo": "hidden-owner/a-docs"}},
                       accounts={"second-owner": "second-login"})
        found = leak_scan.words(cfg)
        for word in ("hidden-owner", "second-owner", "second-login", "jane-docs"):
            self.assertIn(word, found)


class FindTest(Base):
    def test_a_row_wins_then_the_folder(self):
        app = make_repo(self.work / "acme" / "app", "acme-inc/app")
        (app / "docs").mkdir()
        self.assertEqual(docs_home.find(self.cfg(), self.project(app)).source, "folder")
        cfg = self.cfg(docs={"app-docs": {"path": "acme/app/docs", "repo": "jane/app-docs"}})
        home = docs_home.find(cfg, self.project(app))
        self.assertEqual((home.source, home.repo, home.present), ("row", "jane/app-docs", True))
        self.assertEqual(docs_home.start_line(cfg, self.project(app)), "")

    def test_the_docs_home_of_the_org(self):
        app = make_repo(self.work / "acme" / "app", "acme-inc/app")
        home = docs_home.find(self.cfg(), self.project(app))
        self.assertEqual((home.path, home.repo, home.source), (app / "docs", "jane-docs/app-docs", "org"))
        self.assertIn("scrat docs get", docs_home.start_line(self.cfg(), self.project(app)))

    def test_in_repo_default_and_a_skipped_org(self):
        api = make_repo(self.work / "globex" / "api", "globex-inc/api")
        self.assertIsNone(docs_home.find(self.cfg(), self.project(api)))
        self.assertEqual(docs_home.start_line(self.cfg(), self.project(api)), "")
        old = make_repo(self.work / "old" / "x", "old-inc/x")
        cfg = self.cfg(orgs={"skip": {"docs": "jane-docs"}})
        self.assertIsNone(docs_home.find(cfg, self.project(old, cfg)))

    def test_a_worktree_uses_the_docs_of_the_main_checkout(self):
        app = make_repo(self.work / "acme" / "app", "acme-inc/app")
        git(app, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "x")
        git(app, "worktree", "add", "-q", str(self.work / "acme" / "app-fix"))
        project = self.project(self.work / "acme" / "app-fix")
        self.assertEqual(docs_home.find(self.cfg(), project).path, app / "docs")
        (app / "docs").mkdir()
        self.assertTrue(docs_home.find(self.cfg(), project).present)
        self.assertIn(str(app / "docs"), docs_home.start_line(self.cfg(), project))


class GetTest(Base):
    def test_clone_with_the_active_login(self):
        app = make_repo(self.work / "acme" / "app", "acme-inc/app")
        gh = FakeGh()
        lines = docs_home.get(self.cfg(), "app", run=gh)
        self.assertEqual(lines[0], str(app / "docs"))
        self.assertEqual(gh.calls, [(["gh", "repo", "clone", "jane-docs/app-docs", str(app / "docs")], None)])
        self.assertIn('repo = "jane-docs/app-docs"', lines[-1])
        out = subprocess.run(["git", "-C", str(app), "status", "--short"], capture_output=True, text=True)
        self.assertEqual(out.stdout, "")                            # the team repo does not see the docs folder
        self.assertEqual(docs_home.get(self.cfg(), "app", run=gh), [str(app / "docs")])
        self.assertEqual(len(gh.calls), 1)

    def test_a_second_login_only_for_the_child_process(self):
        make_repo(self.work / "acme" / "app", "acme-inc/app")
        cfg = self.cfg(accounts={"Jane-Docs": "jane-two"})
        gh = FakeGh(logins=["jane-two"])
        before = dict(os.environ)
        shown = "\n".join(docs_home.get(cfg, "app", run=gh))
        self.assertEqual(gh.calls[-1][1]["GH_TOKEN"], MARK)
        self.assertNotIn(MARK, shown)
        self.assertEqual(dict(os.environ), before)
        self.assertFalse(any("switch" in args for args, _ in gh.calls))
        docs_home.get(cfg, "app", update=True, run=gh)
        self.assertEqual(gh.calls[-1][0][3:], ["pull", "--ff-only", "--quiet"])
        self.assertEqual(gh.calls[-1][1]["GH_TOKEN"], MARK)

    def test_refusals(self):
        app = make_repo(self.work / "acme" / "app", "acme-inc/app")
        with self.assertRaisesRegex(SystemExit, "gh auth login"):
            docs_home.get(self.cfg(accounts={"jane-docs": "gone"}), "app", run=FakeGh())
        with self.assertRaisesRegex(SystemExit, "could not clone jane-docs/app-docs"):
            docs_home.get(self.cfg(), "app", run=FakeGh(fail=["gh"]))
        with self.assertRaisesRegex(SystemExit, "No docs home for none"):
            docs_home.get(self.cfg(), "none", run=FakeGh())
        with self.assertRaisesRegex(SystemExit, "Clone the code repo first"):
            docs_home.get(self.cfg(docs={"b": {"path": "acme/b/docs", "repo": "jane/b"}}), "b", run=FakeGh())
        with self.assertRaisesRegex(SystemExit, "GitHub repo is not known"):
            docs_home.get(self.cfg(docs={"c": "acme/c"}), "c", run=FakeGh())
        with self.assertRaisesRegex(SystemExit, "more than one docs home"):
            docs_home.get(self.cfg(docs={"a": {"path": "acme/x", "repo": "one/docs"},
                                         "b": {"path": "globex/x", "repo": "two/docs"}}), "docs", run=FakeGh())
        (app / "docs").mkdir()
        with self.assertRaisesRegex(SystemExit, "part of its code repo"):
            docs_home.get(self.cfg(), "app", update=True, run=FakeGh())


class DoctorTest(Base):
    def test_bad_rows(self):
        file = self.work / "scrat.toml"
        file.write_text('[docs]\n"a" = "x/a"\n"b" = { path = "x/b", repo = "o/b" }\n"c" = { repo = "o/c" }\n'
                        '"d" = { path = "x/d", repo = "d" }\n[orgs.one]\ndocs = "repo"\n[orgs.two]\ndocs = "a/b"\n'
                        '[accounts]\n"o" = 3\n', encoding="utf-8")
        self.assertEqual([row[1] for row in doctor.docs_config(file)], ["docs c", "docs d", "docs home two", "account o"])


if __name__ == "__main__":
    unittest.main()
