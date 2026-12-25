"""Tests of the agent files that come with scrat (src/scrat/agents/): each skill names its folder, and the text
gives the scrat commands, not the older script names."""
from pathlib import Path
import re
import unittest

from scrat import init

OLD = re.compile(r"uv run --script|tasks\.py|agent_hook\.py|manage\.py|check-links\.py|tasks-map")


class SkillTest(unittest.TestCase):
    def test_skills_name_their_folder_and_use_scrat_commands(self):
        skills = sorted((init.AGENTS / "claude" / "skills").glob("*/SKILL.md"))
        self.assertEqual([s.parent.name for s in skills], ["scrat-build-notes", "scrat-cross-repo", "scrat-docs",
                                                           "scrat-fix-notes", "scrat-org-setup", "scrat-worklog"])
        for skill in skills:
            text = skill.read_text(encoding="utf-8")
            head = re.match(r"---\nname: ([\w-]+)\ndescription: .+\n(?:[\w-]+: .+\n)*---\n", text)
            self.assertIsNotNone(head, skill)
            self.assertEqual(head.group(1), skill.parent.name)
            self.assertIsNone(OLD.search(text), f"{skill}: {OLD.search(text)}")
            for link in re.findall(r"\]\(([^)#\s]+)\)", text):
                if not link.startswith("http"):
                    self.assertTrue((skill.parent / link).is_file(), f"{skill}: {link}")

    def test_the_skills_follow_the_monthly_design_review(self):
        from scrat import monthly_actions
        texts = {name: (init.AGENTS / "claude" / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
                 for name in ("scrat-docs", "scrat-worklog")}
        for name, text in texts.items():
            self.assertEqual(set(re.findall(r"daily --(\w+)", text)) - {"skip"}, set(monthly_actions.ACTIONS), name)
            self.assertNotIn("December", text, name)                     # the yearly check is in January
        for title in ("Decide the build date of an old design", "Put a design on hold"):
            self.assertIn(f"## {title}\n", texts["scrat-docs"])          # the skill scrat-worklog names both
            self.assertIn(title, " ".join(texts["scrat-worklog"].split()))


if __name__ == "__main__":
    unittest.main()
