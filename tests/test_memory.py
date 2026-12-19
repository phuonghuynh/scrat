"""Tests of scrat.memory and scrat.doctor with a fake `run` and `which`: no Docker, no client."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from scrat import doctor, memory


class FakeRun:
    """Records each command; answers from a table of (first words) -> (exit code, stdout)."""

    def __init__(self, answers=None):
        self.calls, self.answers = [], answers or {}

    def __call__(self, args, **kwargs):
        self.calls.append(list(args))
        for head, (code, out) in self.answers.items():
            if " ".join(args).startswith(head) or head in " ".join(args):
                if code != 0 and kwargs.get("check"):
                    raise subprocess.CalledProcessError(code, args)
                return subprocess.CompletedProcess(args, code, out, "")
        return subprocess.CompletedProcess(args, 0, "", "")


def which(name):
    return f"/bin/{name}"


class MemoryTest(unittest.TestCase):
    def test_compose_uses_the_home_and_the_project_name(self):
        home = Path("/notes")
        command = memory.compose(home, {})
        self.assertEqual(command[:3], ["docker", "compose", "-f"])
        self.assertTrue(command[3].endswith("compose.yaml"))
        self.assertEqual(command[4:], ["--project-directory", str(home), "-p", "scrat-memory"])
        self.assertEqual(memory.compose(home, {"memory": {"compose_project": "old-stack"}})[-1], "old-stack")

    def test_package_files(self):
        self.assertTrue(memory.COMPOSE_FILE.is_file())
        self.assertIn("./knowledge:/notes", memory.COMPOSE_FILE.read_text(encoding="utf-8"))
        self.assertIn("bm_search", memory.SMOKE.read_text(encoding="utf-8"))

    def test_up_starts_indexes_and_registers(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            run = FakeRun({"/bin/claude mcp get": (1, "")})
            lines = memory.up(home, {}, "claude", run, which)
            self.assertTrue((home / "knowledge").is_dir())
            self.assertEqual(run.calls[0][-3:], ["up", "-d", "--wait"])
            self.assertEqual(run.calls[1][-6:], ["exec", "-T", "memory", "test", "-d", "/notes"])
            self.assertEqual(run.calls[2][-7:], ["exec", "-T", "memory", "basic-memory", "project", "index", "main"])
            self.assertEqual(run.calls[3], ["/bin/claude", "mcp", "get", "basic-memory"])
            self.assertEqual(run.calls[4], ["/bin/claude", "mcp", "add", "--scope", "user", "basic-memory", "--",
                                            "/bin/scrat", "--home", str(home), "memory", "mcp"])
            self.assertEqual(lines[-1], "claude: basic-memory registered")

    def test_up_makes_the_container_again_when_its_notes_folder_is_gone(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = FakeRun({"test -d /notes": (1, "")})
            memory.up(Path(tmp), {}, "none", run, which)
            self.assertEqual(run.calls[2][-5:], ["up", "-d", "--wait", "--force-recreate", "memory"])
            self.assertEqual(run.calls[3][-3:], ["project", "index", "main"])

    def test_register_keeps_ours_and_refuses_another(self):
        home = Path("/notes/home")
        ours = FakeRun({"/bin/codex mcp get": (0, f"command: scrat --home {home} memory mcp")})
        self.assertEqual(memory.register("codex", home, ours, which), "codex: basic-memory is already registered")
        self.assertEqual(len(ours.calls), 1)
        other = FakeRun({"/bin/claude mcp get": (0, "command: docker compose -f /elsewhere/compose.yaml")})
        with self.assertRaises(SystemExit):
            memory.register("claude", home, other, which)
        with self.assertRaises(SystemExit):
            memory.register("claude", home, other, lambda name: None)


class DoctorTest(unittest.TestCase):
    def test_tools(self):
        rows = doctor.tools(lambda n: None if n == "claude" else f"/bin/{n}", FakeRun({"gh auth status": (1, "")}))
        state = {name: ok for _, name, ok, _ in rows}
        self.assertFalse(state["claude"])
        self.assertTrue(state["git"])
        self.assertFalse(state["gh login"])
        self.assertTrue(state["scrat"])                                             # no pin: in step
        pinned = doctor.tools(lambda n: f"/bin/{n}", FakeRun({}), cfg={"kit": {"version": "v9.9.9"}})
        row = next(r for r in pinned if r[1] == "scrat")
        self.assertFalse(row[2])
        self.assertIn("pinned v9.9.9: run uv tool install --force git+https://github.com/phuonghuynh/scrat@v9.9.9",
                      row[3])

    def test_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            rows = doctor.config(home, home / "scrat.toml", home / "scrat.local.toml")
            self.assertEqual([r[2] for r in rows], [True, False, False, None, False])
            (home / ".git").mkdir()
            (home / "knowledge").mkdir()
            (home / "scrat.toml").write_text("[orgs.acme]\n", encoding="utf-8")
            (home / "scrat.local.toml").write_text("bad = \n", encoding="utf-8")
            rows = doctor.config(home, home / "scrat.toml", home / "scrat.local.toml")
            self.assertEqual([r[2] for r in rows], [True, True, True, False, True])
            self.assertIn("fix the TOML", rows[3][3])
        missing = doctor.config(Path(tmp) / "none", Path("x"), Path("y"))
        self.assertEqual(len(missing), 1)
        self.assertFalse(missing[0][2])

    def test_memory_and_report(self):
        home = Path("/notes/home")
        run = FakeRun({"docker info": (0, "27.0"), " ps --status running --services": (0, "db\nmemory\n"),
                       "claude mcp get": (0, f"scrat --home {home} memory mcp")})
        rows = doctor.memory(home, {}, run, which)
        self.assertEqual([r[2] for r in rows], [True, True, True])
        text, code = doctor.report(rows)
        self.assertEqual(code, 0)
        self.assertIn("all checks pass", text)
        down = FakeRun({"docker info": (1, "")})
        rows = doctor.memory(home, {}, down, lambda n: f"/bin/{n}" if n == "docker" else None)
        self.assertEqual([r[2] for r in rows], [False, None])
        text, code = doctor.report(rows)
        self.assertEqual(code, 1)
        self.assertIn("FAIL", text)
        self.assertEqual(doctor.memory(home, {}, down, lambda n: None)[0][2], None)


if __name__ == "__main__":
    unittest.main()
