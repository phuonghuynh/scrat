"""Tests of the install parts: agent files, hook setup, `scrat install`, `scrat init` and `scrat register`.
Temp folders only: CLAUDE_CONFIG_DIR and CODEX_HOME point into a temp folder; no network, no Docker."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest
from unittest import mock

from scrat import agent_files, hook_setup, init, install, register

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.com"}


def which(name):
    return f"/opt/bin/{name}"


class TempHome(unittest.TestCase):
    """A temp Claude home, Codex home and notes repo with agents/."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(os.path.realpath(self.tmp.name))
        self.claude, self.codex, self.notes = base / "claude", base / "codex", base / "notes"
        self.agents = self.notes / "agents"
        self.env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.claude), "CODEX_HOME": str(self.codex),
                                                **GIT_ENV})
        self.env.start()
        (self.agents / "claude" / "skills" / "demo").mkdir(parents=True)
        (self.agents / "claude" / "skills" / "demo" / "SKILL.md").write_text("---\nname: demo\n---\n")
        (self.agents / "claude" / "agents").mkdir()
        (self.agents / "claude" / "agents" / "helper.md").write_text("---\nname: helper\n---\n")
        (self.agents / "claude" / "CLAUDE.md").write_text("# rules\n")
        (self.agents / "codex").mkdir()
        (self.agents / "codex" / "AGENTS.md").write_text("# codex rules\n")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()


class AgentFilesTest(TempHome):
    def test_install_preview_apply_and_drift(self):
        self.assertEqual(len(agent_files.drift(self.agents)), 4)               # nothing installed yet
        agent_files.install(False, agents=self.agents)
        self.assertFalse(self.claude.exists())                                 # a preview writes nothing
        agent_files.install(True, agents=self.agents)
        modes = {kind: mode for kind, _, _, mode in agent_files.items(self.agents)}
        skill = self.claude / "skills" / "demo"
        self.assertTrue(agent_files.is_link(skill) if modes["skill"] != "copy" else skill.is_dir())
        self.assertEqual(agent_files.state(self.agents / "claude" / "agents" / "helper.md",
                                           self.claude / "agents" / "helper.md", modes["subagent"]), "ok")
        self.assertIn(f"@{(self.agents / 'claude' / 'CLAUDE.md').as_posix()}", (self.claude / "CLAUDE.md").read_text())
        self.assertIn("Managed by scrat", (self.claude / "CLAUDE.md").read_text())
        self.assertEqual((self.codex / "AGENTS.md").read_text(), "# codex rules\n")
        self.assertEqual(agent_files.drift(self.agents), [])
        (self.codex / "AGENTS.md").write_text("# edited by hand\n")
        self.assertEqual(agent_files.drift(self.agents), [("codex", "AGENTS.md", "differs")])

    def test_same_content_is_backed_up_outside_skills(self):
        old = self.claude / "skills" / "demo"
        old.mkdir(parents=True)
        (old / "SKILL.md").write_text("---\nname: demo\n---\n")
        agent_files.install(True, agents=self.agents)
        self.assertEqual([p.name for p in (self.claude / "skills").iterdir()], ["demo"])   # no second skill
        self.assertEqual(len(list((self.claude / "scrat-backup").rglob("SKILL.md"))), 1)

    def test_differs_needs_replace(self):
        rules = self.claude / "CLAUDE.md"
        rules.parent.mkdir(parents=True)
        rules.write_text("# my own rules\n")
        report = agent_files.install(True, agents=self.agents)
        self.assertEqual(rules.read_text(), "# my own rules\n")                # skipped without --replace
        self.assertTrue(any("skip (differs" in line for line in report))
        agent_files.install(True, replace=True, agents=self.agents)
        self.assertIn("@", rules.read_text())
        self.assertEqual(len(list((self.claude / "scrat-backup").rglob("CLAUDE.md"))), 1)

    def test_a_broken_link_is_fixed(self):
        (self.claude / "skills").mkdir(parents=True)
        try:
            os.symlink(self.claude / "gone", self.claude / "skills" / "demo", target_is_directory=True)
        except OSError:
            self.skipTest("this device cannot make a symlink")
        agent_files.install(True, agents=self.agents)
        self.assertEqual((self.claude / "skills" / "demo" / "SKILL.md").read_text(), "---\nname: demo\n---\n")

    def test_remove_and_import_home(self):
        agent_files.install(True, agents=self.agents)
        agent_files.remove(True, agents=self.agents)
        self.assertFalse((self.claude / "CLAUDE.md").exists())
        self.assertTrue((self.codex / "AGENTS.md").exists())                   # copies stay
        fresh = self.notes.parent / "fresh" / "agents"
        (self.claude / "skills" / "own").mkdir(parents=True)
        (self.claude / "skills" / "own" / "SKILL.md").write_text("x")
        (self.claude / "skills" / "synced").mkdir()
        (self.claude / "CLAUDE.md").write_text("# home rules\n")
        agent_files.import_home(True, agents=fresh)
        self.assertTrue((fresh / "claude" / "skills" / "own" / "SKILL.md").is_file())
        self.assertFalse((fresh / "claude" / "skills" / "synced").exists())   # account-synced skills stay out
        self.assertEqual((fresh / "claude" / "CLAUDE.md").read_text(), "# home rules\n")


class HookSetupTest(TempHome):
    def test_plan_keeps_other_hooks_and_replaces_old_ones(self):
        old = {"type": "command", "command": 'uv run --script "/x/agent-memory/hooks/agent_hook.py" start'}
        other = {"type": "command", "command": "other-tool stop"}
        hooks = {"SessionStart": [{"hooks": [old]}], "Stop": [{"hooks": [other]}]}
        plan = hook_setup.planned(hooks, self.notes, which)
        starts = [h["command"] for g in plan["SessionStart"] for h in g["hooks"]]
        self.assertEqual(starts, [f'"/opt/bin/scrat" --home "{self.notes.as_posix()}" hook start'])
        stops = [h["command"] for g in plan["Stop"] for h in g["hooks"]]
        self.assertIn("other-tool stop", stops)
        self.assertTrue(any(g.get("hooks")[0].get("async") for g in plan["PostToolUse"]))
        removed = hook_setup.planned(plan, self.notes, which, add=False)
        self.assertNotIn("SessionStart", removed)
        self.assertEqual(removed["Stop"], [{"hooks": [other]}])

    def test_ours_on_each_platform(self):
        for command in ('"/opt/bin/scrat" --home "/n" hook start', '"C:/x/Scripts/scrat.EXE" --home "C:/n" hook stop',
                        '"C:\\x\\Scripts\\scrat.exe" --home "C:/n" hook record',
                        'uv run --script "/x/agent-memory/hooks/agent_hook.py" start'):
            self.assertTrue(hook_setup.ours({"command": command}), command)
        self.assertFalse(hook_setup.ours({"command": "other-tool hook start"}))
        plan = hook_setup.planned({}, self.notes, lambda n: "C:\\x\\Scripts\\scrat.EXE")
        self.assertEqual(len(hook_setup.signature(plan)), 9)

    def test_drift(self):
        local = self.notes / "scrat.local.toml"
        self.assertEqual(hook_setup.drift(self.notes, local, which), ["hooks", "SCRAT_HOME", "scrat.local.toml"])
        settings = {"hooks": hook_setup.planned({}, self.notes, which)}
        self.claude.mkdir()
        (self.claude / "settings.json").write_text(json.dumps(settings))
        local.write_text("")
        self.assertEqual(hook_setup.drift(self.notes, local, which), ["SCRAT_HOME"])
        settings["env"] = {"OTHER": "1", "SCRAT_HOME": "/somewhere/else"}           # another notes repo counts
        (self.claude / "settings.json").write_text(json.dumps(settings))
        self.assertEqual(hook_setup.drift(self.notes, local, which), ["SCRAT_HOME"])
        settings["env"]["SCRAT_HOME"] = self.notes.as_posix()
        (self.claude / "settings.json").write_text(json.dumps(settings))
        self.assertEqual(hook_setup.drift(self.notes, local, which), [])
        settings["hooks"]["PreToolUse"][-1]["matcher"] = "Bash|Read"           # an old matcher counts
        (self.claude / "settings.json").write_text(json.dumps(settings))
        self.assertEqual(hook_setup.drift(self.notes, local, which), ["hooks"])
        (self.claude / "settings.json").write_text("{not json")
        self.assertEqual(hook_setup.drift(self.notes, local, which), ["hooks"])   # never raises


class InstallTest(TempHome):
    def test_no_hooks_before_the_hook_command(self):
        with mock.patch.object(hook_setup, "ready", return_value=False):
            lines = install.run(self.notes, self.notes / "scrat.local.toml", apply=True)
        self.assertIn("no `hook` command yet", lines[0])
        self.assertFalse((self.claude / "settings.json").exists())
        self.assertTrue((self.notes / "scrat.local.toml").is_file())
        rules = (self.agents / "claude" / "CLAUDE.md").read_text()
        self.assertIn("Repository memory before project work", rules)             # managed rules get the rule

    def test_preview_apply_backup_and_remove(self):
        self.claude.mkdir()
        (self.claude / "settings.json").write_text(json.dumps({"model": "x", "hooks": {}, "env": {"OTHER": "1"}}))
        local = self.notes / "scrat.local.toml"
        with mock.patch.object(hook_setup, "ready", return_value=True):
            preview = install.run(self.notes, local)
            self.assertTrue(any(line.startswith("hook add     SessionStart") for line in preview))
            self.assertEqual(sum("PostToolUse (in the background):" in line for line in preview), 1)
            self.assertIn(f"env add     SCRAT_HOME={self.notes.as_posix()}", preview)
            self.assertEqual(json.loads((self.claude / "settings.json").read_text())["hooks"], {})
            install.run(self.notes, local, apply=True)
            settings = json.loads((self.claude / "settings.json").read_text())
            self.assertEqual(settings["model"], "x")
            self.assertIn("SessionStart", settings["hooks"])
            self.assertEqual(settings["env"], {"OTHER": "1", "SCRAT_HOME": self.notes.as_posix()})
            self.assertTrue((self.claude / "settings.json.scrat.bak").is_file())
            again = install.run(self.notes, local)
            self.assertFalse(any(line.startswith(("hook add", "hook remove", "env add")) for line in again))
            self.assertIn(f"env keep    SCRAT_HOME={self.notes.as_posix()}", again)
            install.run(self.notes, local, apply=True, remove=True)
        settings = json.loads((self.claude / "settings.json").read_text())
        self.assertEqual(settings["hooks"], {})
        self.assertEqual(settings["env"], {"OTHER": "1"})                         # other keys stay

    def test_commands_are_linked_like_subagents(self):
        commands = self.agents / "claude" / "commands"
        commands.mkdir(parents=True)
        (commands / "acme-deploy.md").write_text("Deploy the acme app.\n", encoding="utf-8")
        with mock.patch.object(hook_setup, "ready", return_value=True):
            install.run(self.notes, self.notes / "scrat.local.toml", apply=True)
        target = self.claude / "commands" / "acme-deploy.md"
        self.assertEqual(target.read_text(encoding="utf-8"), "Deploy the acme app.\n")
        self.assertTrue(target.is_symlink() or os.name == "nt")


class RuleTargetTest(unittest.TestCase):
    def test_the_codex_file_only_on_a_device_with_codex(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            env = {"CLAUDE_CONFIG_DIR": str(base / "claude"), "CODEX_HOME": str(base / "codex")}
            with mock.patch.dict(os.environ, env):
                none = lambda name: None                                              # noqa: E731
                self.assertEqual(install.rule_targets(base / "notes", none), [base / "claude" / "CLAUDE.md"])
                self.assertEqual(install.rule_targets(base / "notes", lambda name: "/bin/codex")[1],
                                 base / "codex" / "AGENTS.md")
                (base / "codex").mkdir()
                (base / "codex" / "AGENTS.override.md").write_text("x\n", encoding="utf-8")
                self.assertEqual(install.rule_targets(base / "notes", none)[1], base / "codex" / "AGENTS.override.md")


class FakeGh:
    """gh with a login and a repo .scrat that exists (private or public) or not; git runs for real."""
    def __init__(self, login="example-owner", exists=None):
        self.login, self.exists, self.calls = login, exists, []

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        if args[0] != "gh":
            return subprocess.run(args, **kwargs)
        if args[:3] == ["gh", "api", "user"]:
            return subprocess.CompletedProcess(args, 0 if self.login else 1, f"{self.login or ''}\n", "")
        if args[:3] == ["gh", "repo", "view"]:
            if self.exists is None:
                return subprocess.CompletedProcess(args, 1, "", "not found")
            return subprocess.CompletedProcess(args, 0, "true\n" if self.exists == "private" else "false\n", "")
        if args[:3] == ["gh", "repo", "create"]:
            self.exists = "private"
        if args[:3] == ["gh", "repo", "clone"]:
            Path(args[4]).mkdir(parents=True)
            (Path(args[4]) / "scrat.toml").write_text("", encoding="utf-8")
        return subprocess.CompletedProcess(args, 0, "", "")


class RecallRuleTest(unittest.TestCase):
    def test_a_rule_in_the_words_of_the_user_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "CLAUDE.md"
            self.assertFalse(install.has_rule(file))
            for text, has in ((install.RULE, True),
                              ("Before work, use `bm_read` on `repos/github.com/owner/repo/index.md`.\n", True),
                              ("Use `bm_read` for notes.\n", False), ("See repos/github.com/owner/repo/index.md\n", False)):
                file.write_text(text, encoding="utf-8")
                self.assertEqual(install.has_rule(file), has, text)


class InitTest(unittest.TestCase):
    def test_init_writes_commits_and_refuses_a_full_folder(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, GIT_ENV):
            folder = Path(tmp) / "notes"
            lines = init.init(folder, False)                                    # --no-repo: a local home
            self.assertIn("Next: scrat --home", lines[-1])
            for name in ("scrat.toml", "scrat.local.toml", ".gitignore", "knowledge/.gitkeep",
                         "agents/claude/skills/scrat-docs/SKILL.md",
                         "agents/claude/skills/scrat-docs/record-template.md",
                         "agents/claude/skills/scrat-fix-notes/SKILL.md",
                         "agents/claude/skills/scrat-worklog/SKILL.md"):
                self.assertTrue((folder / name).is_file(), name)
            tracked = subprocess.run(["git", "-C", str(folder), "ls-files"], capture_output=True, text=True).stdout
            self.assertNotIn("scrat.local.toml", tracked)                       # the device file stays local
            self.assertIn("scrat.toml", tracked)
            self.assertIn("agents/claude/skills/scrat-fix-notes/SKILL.md", tracked)
            self.assertIn('# "github.com/your-company"', (folder / "scrat.toml").read_text(encoding="utf-8"))
            pin = tomllib.loads((folder / "scrat.toml").read_text(encoding="utf-8"))["kit"]["version"]
            self.assertEqual(pin, "v" + __import__("scrat").__version__)
            self.assertNotIn('"github.com/example-owner"', (folder / "scrat.toml").read_text(encoding="utf-8"))
            with self.assertRaises(SystemExit):
                init.init(folder, False)

    def test_the_default_home_is_dot_scrat(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {**GIT_ENV, "HOME": tmp,
                                                                                 "USERPROFILE": tmp}):
            lines = init.init(None, False)
            self.assertTrue((Path(tmp) / ".scrat" / "scrat.toml").is_file())
            self.assertEqual(lines[-1], "Next: scrat org list (your orgs), scrat install (a preview), then scrat memory up "
                         "--client claude")

    def test_yes_makes_the_private_repo_dot_scrat_of_the_gh_login(self):
        gh = FakeGh()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, GIT_ENV):
            lines = init.init(Path(tmp) / "n", True, gh, which)
            create = next(c for c in gh.calls if c[:3] == ["gh", "repo", "create"])
            self.assertEqual(create[3], "example-owner/.scrat")
            self.assertIn("--private", create)
            self.assertIn("Private GitHub repo: example-owner/.scrat", lines)
            shared = tomllib.loads((Path(tmp) / "n" / "scrat.toml").read_text(encoding="utf-8"))
            self.assertEqual(shared["remotes"], {"github.com/example-owner": "personal"})

    def test_a_terminal_asks_and_enter_means_yes(self):
        gh, asked = FakeGh(), []
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, GIT_ENV):
            init.init(Path(tmp) / "n", None, gh, which, ask=lambda q: asked.append(q) or "", interactive=True)
            self.assertEqual(asked, [init.CREATE + " [Y/n] "])
            self.assertTrue(any(c[:3] == ["gh", "repo", "create"] for c in gh.calls))
            gh = FakeGh()
            init.init(Path(tmp) / "m", None, gh, which, ask=lambda q: "n", interactive=True)
            self.assertFalse(any(c[:3] == ["gh", "repo", "create"] for c in gh.calls))   # no: a local home
            self.assertTrue((Path(tmp) / "m" / "scrat.toml").is_file())

    def test_no_terminal_and_no_flag_stops_before_any_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit) as stop:
                init.init(Path(tmp) / "n", None, FakeGh(), which, interactive=False)
            self.assertIn("scrat init --yes", str(stop.exception))
            self.assertFalse((Path(tmp) / "n").exists())

    def test_a_second_device_clones_the_repo_and_a_public_one_is_refused(self):
        gh = FakeGh(exists="private")
        with tempfile.TemporaryDirectory() as tmp:
            lines = init.init(Path(tmp) / "n", True, gh, which)
            self.assertEqual(lines[0], f"Cloned example-owner/.scrat into {(Path(tmp) / 'n').resolve()}.")
            self.assertFalse(any(c[:3] == ["gh", "repo", "create"] for c in gh.calls))
            with self.assertRaises(SystemExit) as stop:
                init.init(Path(tmp) / "m", True, FakeGh(exists="public"), which)
            self.assertIn("is public", str(stop.exception))
            self.assertFalse((Path(tmp) / "m").exists())                       # nothing written

    def test_no_repo_still_gets_the_owner_rule(self):
        gh = FakeGh()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, GIT_ENV):
            init.init(Path(tmp) / "n", False, gh, which)                          # --no-repo, with a gh login
            self.assertFalse(any(c[:3] in (["gh", "repo", "create"], ["gh", "repo", "view"]) for c in gh.calls))
            shared = tomllib.loads((Path(tmp) / "n" / "scrat.toml").read_text(encoding="utf-8"))
            self.assertEqual(shared["remotes"], {"github.com/example-owner": "personal"})

    def test_no_gh_login_gives_a_local_home(self):
        gh = FakeGh(login=None)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, GIT_ENV):
            lines = init.init(Path(tmp) / "n", True, gh, which)
            self.assertTrue(any(line.startswith("No gh login: a local home only") for line in lines))
            self.assertFalse(any(c[:3] == ["gh", "repo", "create"] for c in gh.calls))


class RegisterTest(unittest.TestCase):
    def test_plan_links_a_doc_and_refuses_a_bad_remote(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, GIT_ENV):
            base = Path(os.path.realpath(tmp))
            source, home = base / "app", base / "notes"
            (source / "docs").mkdir(parents=True)
            (home / "knowledge").mkdir(parents=True)
            (source / "docs" / "guide.md").write_text("# guide\n")
            subprocess.run(["git", "init", "-q", str(source)], check=True)
            subprocess.run(["git", "-C", str(source), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(source), "commit", "-q", "-m", "x"], check=True)
            subprocess.run(["git", "-C", str(source), "remote", "add", "origin",
                            "https://github.com/Example-Owner/App.git"], check=True)
            copies = register.plan(home, source, docs=["docs/guide.md"])
            [(path, data)] = copies.items()
            self.assertEqual(path, home / "knowledge" / "repos" / "github.com" / "example-owner" / "app" / "index.md")
            self.assertIn("- `docs/guide.md`: https://github.com/example-owner/app/blob/HEAD/docs/guide.md",
                          data.decode())
            subprocess.run(["git", "-C", str(source), "remote", "set-url", "origin",
                            "https://user:x@github.com/example-owner/app.git"], check=True)   # scan: allow
            with self.assertRaises(SystemExit):
                register.plan(home, source)


if __name__ == "__main__":
    unittest.main()
