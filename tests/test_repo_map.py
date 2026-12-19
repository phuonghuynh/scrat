"""Tests of scrat.repo_map: the home, the config files, the project and org of a folder. Temp folders only."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from scrat import repo_map


def git(path, *args):
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


class HomeTest(unittest.TestCase):
    def test_env_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(repo_map.find_home(cwd=tmp, env={"SCRAT_HOME": tmp}), Path(tmp).resolve())

    def test_nearest_folder_with_a_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve() / "notes"
            deep = home / "knowledge" / "repos"
            deep.mkdir(parents=True)
            (home / "scrat.toml").write_text("", encoding="utf-8")
            self.assertEqual(repo_map.find_home(cwd=deep, env={}), home)

    def test_old_name_and_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            self.assertEqual(repo_map.find_home(cwd=home, env={}), Path.home() / "agent-memory")
            (home / "tasks-map.local.toml").write_text("", encoding="utf-8")
            self.assertEqual(repo_map.find_home(cwd=home, env={}), home)

    def test_config_paths_new_name_first_then_old(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.assertEqual(repo_map.config_paths(home, {}), (home / "scrat.toml", home / "scrat.local.toml"))
            (home / "tasks-map.toml").write_text("", encoding="utf-8")
            (home / "tasks-map.local.toml").write_text("", encoding="utf-8")
            self.assertEqual(repo_map.config_paths(home, {}), (home / "tasks-map.toml", home / "tasks-map.local.toml"))
            (home / "scrat.toml").write_text("", encoding="utf-8")
            self.assertEqual(repo_map.config_paths(home, {})[0], home / "scrat.toml")
            self.assertEqual(repo_map.config_paths(home, {"SCRAT_MAP": "/x/m.toml"})[0], Path("/x/m.toml"))


class RepoMapTest(unittest.TestCase):
    def test_remote_forms(self):
        cases = {
            "https://github.com/Owner/Repo.git": "github.com/owner/repo",
            "git@github.com:owner/repo.git": "github.com/owner/repo",
            "ssh://git@github.com/owner/repo": "github.com/owner/repo",
            "https://user@bitbucket.org/acme-it/billing.git": "bitbucket.org/acme-it/billing",
        }
        for url, key in cases.items():
            match = repo_map.REMOTE.match(url)
            self.assertEqual(f"{match.group(1).lower()}/{match.group(2).lower()}", key, url)

    def test_find_project_order_and_nested_docs(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            repo = work / "acme" / "app"
            docs = repo / "docs"
            docs.mkdir(parents=True)
            git(repo, "init", "-q")
            git(repo, "remote", "add", "origin", "https://github.com/example-owner/app.git")
            git(docs, "init", "-q")
            git(docs, "remote", "add", "origin", "https://github.com/example-owner/app-docs.git")
            shared = {"groups": {"acme": "acme"}, "remotes": {"github.com/example-owner": "personal"},
                      "orgs": {"acme": {"calendar": "knowledge/tasks/acme"}}}
            local = {"work_root": str(work)}
            project = repo_map.find_project(docs, shared, local)
            self.assertEqual(project.top, repo)
            self.assertEqual(project.key, "github.com/example-owner/app")
            self.assertEqual(project.org, "acme")                       # the group wins over the remote
            old = work / "acme" / "old"
            old.mkdir()
            git(old, "init", "-q")
            git(old, "remote", "add", "origin", "https://bitbucket.org/acme-it/old.git")
            self.assertEqual(repo_map.find_project(old, shared, local).org, "acme")
            shared["remotes"]["bitbucket.org"] = "skip"                 # a host key; skip wins over the group
            self.assertEqual(repo_map.find_project(old, shared, local).org, "skip")
            shared["repos"] = {"acme/app": "skip"}
            self.assertEqual(repo_map.find_project(repo, shared, local).org, "skip")
            self.assertIsNone(repo_map.find_project(work, shared, local))


class LocalMapTest(unittest.TestCase):
    def test_local_keys_win_and_tables_merge(self):
        shared = {"orgs": {"a": {"calendar": "x", "hub": "h"}}, "remotes": {"github.com/o": "a"}}
        local = {"orgs": {"a": {"calendar": "y"}}, "unmatched": "skip"}
        self.assertEqual(repo_map.merge(shared, local),
                         {"orgs": {"a": {"calendar": "y", "hub": "h"}}, "remotes": {"github.com/o": "a"},
                          "unmatched": "skip"})
        self.assertEqual(shared["orgs"]["a"]["calendar"], "x")         # the shared map is not changed

    def test_unmatched(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            repo = work / "clone"
            repo.mkdir()
            git(repo, "init", "-q")
            git(repo, "remote", "add", "origin", "https://github.com/someone/clone.git")
            local = {"work_root": str(work)}
            self.assertIsNone(repo_map.find_project(repo, {}, local).org)                       # default: ask
            self.assertEqual(repo_map.find_project(repo, {}, {**local, "unmatched": "skip"}).org, "skip")


if __name__ == "__main__":
    unittest.main()
