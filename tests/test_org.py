"""Tests of scrat org: the config edits, list, add, skip and scan. Temp folders, made-up orgs and a fake gh only."""
from contextlib import redirect_stdout
from datetime import date
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
from types import SimpleNamespace
import unittest
from unittest import mock

from scrat import config_edit, docs_home, org, org_scan, repo_map

TODAY = date(2026, 12, 25)
SHARED = """# my config
[orgs.acme]
docs = "jane-docs"            # another account
hub = "acme/map.md"

[orgs.globex]
calendar = "tasks.local/globex"
notes = false

[remotes]                      # owners
"github.com/acme-inc" = "acme"
"github.com/globex-inc" = "globex"

# the docs table
[docs]
"old-docs" = "acme/old/docs"   # keep this comment
"""


def git(path, *args, day="2026-12-01"):
    env = {**os.environ, "GIT_AUTHOR_DATE": f"{day}T10:00:00", "GIT_COMMITTER_DATE": f"{day}T10:00:00"}
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.com", *args], check=True,
                   capture_output=True, env=env)


def make_repo(folder, url=None, files=(), day="2026-12-01"):
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q")
    if url:
        git(folder, "remote", "add", "origin", f"https://github.com/{url}.git")
    for name in files:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text("x\n", encoding="utf-8")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "--allow-empty", "-m", "x", day=day)
    return folder


class EditTest(unittest.TestCase):
    def test_rows_go_to_their_table_and_the_rest_stays(self):
        rows = [(("remotes",), "github.com/new-inc", "skip"), (("orgs", "acme"), "docs", "repo"),
                (("docs",), "app-docs", {"path": "acme/app/docs", "repo": "jane/app-docs"}),
                (("orgs", "new"), "notes", False)]
        text = config_edit.edited(SHARED, rows)
        data = tomllib.loads(text)
        self.assertEqual(data["docs"]["app-docs"], {"path": "acme/app/docs", "repo": "jane/app-docs"})
        self.assertIs(data["orgs"]["new"]["notes"], False)
        self.assertEqual(data["orgs"]["acme"]["docs"], "repo")
        for line in ("# my config", "# the docs table", '"old-docs" = "acme/old/docs"   # keep this comment'):
            self.assertIn(line, text)
        self.assertLess(text.index("new-inc"), text.index("# the docs table"))

    def test_a_form_that_it_cannot_edit_is_refused(self):
        for text in ('orgs = { acme = { docs = "repo" } }\n', 'orgs.acme.docs = "repo"\n'):
            with self.assertRaisesRegex(SystemExit, "Nothing was written"):
                config_edit.edited(text, [(("orgs", "acme"), "docs", "jane")])

    def test_an_array_of_more_lines_stays(self):
        text = '[notes]\nretired = [\n  "a",\n  "b"]\n[x]\ny = 1\n'
        self.assertEqual(tomllib.loads(config_edit.edited(text, [(("notes",), "new", "v")]))["notes"],
                         {"retired": ["a", "b"], "new": "v"})


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.work, self.home = self.base / "work", self.base / "home"
        self.work.mkdir()
        (self.home / "knowledge" / "acme").mkdir(parents=True)
        self.shared, self.local = self.home / "scrat.toml", self.home / "scrat.local.toml"
        self.shared.write_text(SHARED, encoding="utf-8")
        self.local.write_text(f'work_root = "{self.work.as_posix()}"\n\n[groups]\nacme = "acme"\nglobex = "globex"\n',
                              encoding="utf-8")
        for name, value in (("ROOT", self.home), ("MAP", self.shared), ("LOCAL_MAP", self.local),
                            ("KNOWLEDGE", self.home / "knowledge")):
            patch = mock.patch.object(repo_map, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def cfg(self):
        return repo_map.load_maps()[0]

    def org(self, *argv):
        with redirect_stdout(io.StringIO()) as out:
            org.main(list(argv))
        return out.getvalue()

    def files(self):
        return self.shared.read_text(encoding="utf-8"), self.local.read_text(encoding="utf-8")


class AnswerTest(Base):
    def test_list_shows_the_owners_with_no_answer_first(self):
        make_repo(self.work / "acme" / "app", "acme-inc/app")
        make_repo(self.work / "loose", "someone/loose")
        out = self.org("list")
        self.assertIn("| github.com/acme-inc | acme | 1 | acme |", out)
        self.assertLess(out.index("| github.com/someone | . | 1 | no answer |"), out.index("acme-inc"))
        self.assertIn("No answer yet: 1 owner(s)", out)
        self.org("skip", "--owner", "Someone", "--apply")
        self.assertIn("| github.com/someone | . | 1 | do not care |", self.org("list"))

    def test_add_is_a_preview_until_apply(self):
        before = self.files()
        out = self.org("add", "initech", "--owner", "Initech-Inc", "--folder", "initech")
        self.assertIn("Nothing was written", out)
        self.assertEqual(self.files(), before)
        self.org("add", "initech", "--owner", "Initech-Inc", "--folder", "initech", "--apply")
        cfg = self.cfg()
        self.assertEqual(cfg["orgs"]["initech"], {"calendar": "tasks.local/initech", "notes": False, "docs": "repo"})
        self.assertEqual((cfg["remotes"]["github.com/initech-inc"], cfg["groups"]["initech"]), ("initech", "initech"))
        repo = make_repo(self.work / "initech" / "api", "initech-inc/api")
        self.assertEqual(repo_map.find_project(repo).org, "initech")

    def test_add_with_the_docs_in_an_account(self):
        out = self.org("add", "initech", "--owner", "initech-inc", "--folder", "initech", "--docs", "jane-two", "--login",
                       "jane-two", "--apply")
        cfg = self.cfg()
        self.assertEqual(cfg["orgs"]["initech"], {"calendar": "knowledge/tasks/initech", "docs": "jane-two"})
        self.assertEqual(cfg["accounts"], {"jane-two": "jane-two"})
        self.assertIn("Check that the org permits it", out)

    def test_a_skipped_org_can_come_back_and_another_org_is_safe(self):
        self.org("skip", "--owner", "initech-inc", "--folder", "initech", "--apply")
        self.assertEqual(self.cfg()["groups"]["initech"], "skip")
        self.org("add", "initech", "--owner", "initech-inc", "--folder", "initech", "--apply")
        self.assertEqual(self.cfg()["remotes"]["github.com/initech-inc"], "initech")
        before = self.files()
        for argv in (["skip", "--owner", "acme-inc", "--apply"], ["skip", "--apply"],
                     ["add", "other", "--owner", "acme-inc", "--folder", "x", "--apply"],
                     ["add", "other", "--owner", "o", "--folder", "../x", "--apply"],
                     ["add", "Bad Name", "--owner", "o", "--folder", "x", "--apply"],
                     ["add", "other", "--owner", "a/b", "--folder", "x", "--apply"]):
            with self.assertRaises(SystemExit, msg=argv):
                self.org(*argv)
        self.assertEqual(self.files(), before)

    def test_an_own_server_and_no_folder(self):
        out = self.org("add", "initech", "--host", "ghe.initech.example", "--apply")
        self.assertNotIn("groups", out)
        self.assertEqual(self.cfg()["remotes"]["ghe.initech.example"], "initech")
        loose = make_repo(self.work / "tool")
        git(loose, "remote", "add", "origin", "git@ghe.initech.example:some-user/tool.git")
        (loose / "docs" / "proposals").mkdir(parents=True)
        (loose / "docs" / "proposals" / "index.md").write_text("x", encoding="utf-8")
        make_repo(self.work / "acme" / "app", "acme-inc/app")
        self.assertIn("| ghe.initech.example/some-user | . | 1 | initech |", self.org("list"))
        repos, found = org_scan.scan(self.cfg(), "initech", today=TODAY)
        self.assertEqual([(r.rel, r.state) for r in repos], [("tool", "active")])
        self.assertEqual({s.id for s in found}, {"org:map", "tool:docs", "tool:rules"})
        self.org("scan", "initech", "--apply", "tool:docs")
        self.assertEqual(self.cfg()["docs"]["tool-docs"], "tool/docs")
        with self.assertRaisesRegex(SystemExit, "is the org initech"):
            self.org("skip", "--host", "ghe.initech.example", "--apply")

    def test_an_owner_of_an_own_server_with_remote(self):
        self.org("add", "initech", "--host", "ghe.initech.example", "--owner", "team", "--folder", "initech", "--apply")
        calls = []
        def gh(args, env=None, **options):
            calls.append((args, env))
            row = {"name": "api", "isArchived": False, "isEmpty": False, "pushedAt": "2026-12-20T00:00:00Z"}
            return SimpleNamespace(returncode=0, stdout=json.dumps([row, {**row, "name": ".github"}]), stderr="")
        _, found = org_scan.scan(self.cfg(), "initech", True, TODAY, gh)
        self.assertEqual({s.id for s in found}, {"org:map", "api:clone"})
        org_scan.do(self.cfg(), ["api:clone"], found, gh)
        self.assertEqual(calls[-1][0][:4], ["gh", "repo", "clone", "ghe.initech.example/team/api"])
        self.assertTrue(all(env["GH_HOST"] == "ghe.initech.example" for _, env in calls))

    def test_no_terminal_names_the_flags(self):
        with mock.patch("sys.stdin", SimpleNamespace(isatty=lambda: False)), \
                self.assertRaisesRegex(SystemExit, "Give --owner OWNER"):
            self.org("add", "initech")


class ScanTest(Base):
    def ids(self, name="acme", **options):
        repos, found = org_scan.scan(self.cfg(), name, today=TODAY, **options)
        return {r.rel: r.state for r in repos}, {s.id: s for s in found}

    def test_states_and_gaps(self):
        app = make_repo(self.work / "acme" / "app", "acme-inc/app", ["package.json", "api/openapi.yaml", "CLAUDE.md"])
        make_repo(self.work / "acme" / "app-two", "acme-inc/app")
        make_repo(self.work / "acme" / "web", "acme-inc/web", ["Makefile", "docs/index.md"])
        make_repo(self.work / "acme" / "past", "acme-inc/past", day="2025-01-01")
        make_repo(self.work / "acme" / "lib", "stranger/lib")
        (self.home / "knowledge" / "acme" / "map.md").write_text("The app-docs repo. A web-shop.\n", encoding="utf-8")
        states, found = self.ids()
        self.assertEqual(states, {"acme/app": "active", "acme/app-two": "copy", "acme/web": "active",
                                  "acme/past": "old", "acme/lib": "other owner"})
        self.assertEqual(set(found), {"app:docs", "web:rules", "web:map", "past:skip", "lib:skip"})
        self.assertIn("Makefile", found["web:rules"].text)
        out = self.org("scan", "acme")
        self.assertIn("api/openapi.yaml", out)
        self.assertIn("| web | rules, map | Makefile |", out)
        self.assertEqual(self.files()[0], SHARED)                   # read only
        self.assertTrue(app.is_dir())

    def test_an_org_with_docs_in_its_repos(self):
        make_repo(self.work / "globex" / "api", "globex-inc/api", ["docs/proposals/index.md"])
        make_repo(self.work / "globex" / "new", "globex-inc/new")
        _, found = self.ids("globex")
        self.assertEqual(set(found), {"org:map", "api:docs", "api:rules", "new:docs-new", "new:rules"})
        self.org("scan", "globex", "--apply", "api:docs")
        self.assertEqual(self.cfg()["docs"]["api-docs"], "globex/api/docs")
        self.assertEqual(self.cfg()["docs_repos"]["api-docs"], "globex-inc/api")
        self.assertNotIn("api:docs", self.ids("globex")[1])

    def test_the_docs_home_comes_from_the_docs_repos(self):
        api = make_repo(self.work / "globex" / "api", "globex-inc/api", ["CLAUDE.md"])
        make_repo(api / "docs", "jane/api-docs")
        _, found = self.ids("globex")
        self.assertEqual(found["org:docs-home"].rows, [(("orgs", "globex"), "docs", "jane")])
        self.assertIn("api:docs", found)

    def test_github_adds_missing_and_archived_repos(self):
        make_repo(self.work / "acme" / "app", "acme-inc/app", ["CLAUDE.md"])
        make_repo(self.work / "acme" / "past", "acme-inc/past", ["CLAUDE.md"], day="2025-01-01")
        make_repo(self.work / "acme" / "gone", "acme-inc/gone")
        def row(name, archived=False):
            return {"name": name, "isArchived": archived, "isEmpty": False, "pushedAt": "2026-12-20T00:00:00Z"}
        rows = {"acme-inc": [row("app"), row("past"), row("gone", True), row("Fresh"), row("dead", True)],
                "jane-docs": [row("app-docs"), row("notes")]}
        calls = []
        def gh(args, **options):
            calls.append(args)
            if args[2] == "clone":
                make_repo(Path(args[4]), args[3])
            return SimpleNamespace(returncode=0, stdout=json.dumps(rows.get(args[3], [])), stderr="")
        states, found = self.ids(with_remote=True, run=gh)
        self.assertEqual(states, {"acme/app": "active", "acme/past": "active", "acme/gone": "archived"})
        self.assertEqual(set(found), {"org:map", "app:docs", "past:docs-new", "gone:skip", "fresh:clone"})
        org_scan.do(self.cfg(), ["fresh:clone", "app:docs", "gone:skip"], list(found.values()), gh)
        self.assertTrue((self.work / "acme" / "Fresh" / ".git").exists())
        self.assertEqual(self.cfg()["docs_repos"]["app-docs"], "jane-docs/app-docs")
        self.assertEqual(self.cfg()["repos"], {"acme/gone": "skip"})
        self.assertNotIn("acme/gone", self.ids()[0])
        self.assertFalse(any(args[:3] == ["gh", "repo", "create"] for args in calls))

    def test_a_wrong_pick_does_nothing(self):
        make_repo(self.work / "acme" / "past", "acme-inc/past", day="2025-01-01")
        before = self.files()
        _, found = self.ids()
        for picks in (["past:skip", "none:docs"], ["past:skip", "org:map"]):
            with self.assertRaisesRegex(SystemExit, "Nothing was done"):
                org_scan.do(self.cfg(), picks, list(found.values()))
        self.assertEqual(self.files(), before)
        for name in ("skip", "unknown"):
            with self.assertRaisesRegex(SystemExit, "No org"):
                self.ids(name)

    def test_the_start_line_does_not_say_that_the_docs_exist(self):
        app = make_repo(self.work / "acme" / "app", "acme-inc/app")
        self.assertIn("When jane-docs/app-docs exists", docs_home.start_line(self.cfg(), repo_map.find_project(app)))


if __name__ == "__main__":
    unittest.main()
