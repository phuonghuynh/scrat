"""Tests of scrat tasks setup-project: the plan, a new project (fields, the Timeline as the first view, the link to
the repo) and a copy of another project. A fake GraphQL client: no network."""
import re
import unittest

from scrat import worklog_setup


class Fake:
    def __init__(self):
        self.calls, self.views = [], 0

    def graphql(self, query, **variables):
        name = re.search(r"\{\s*(\w+)\(", query).group(1) if query.startswith("mutation") else "query"
        self.calls.append((name, query, variables))
        if "repositoryOwner(login: $o) { id }" in query:
            return {"repositoryOwner": {"id": "U1"}, "repository": {"id": "R1"}}
        if "projectV2(number: $n)" in query:
            return {"repositoryOwner": {"projectV2": {"id": "P0"}}}
        if "createProjectV2(" in query:
            return {"createProjectV2": {"projectV2": {"id": "P1", "number": 7, "views": {"nodes": [{"id": "V1"}]}}}}
        if "copyProjectV2(" in query:
            return {"copyProjectV2": {"projectV2": {"id": "P2", "number": 8}}}
        if "createProjectV2View(" in query:
            self.views += 1
            return {"createProjectV2View": {"projectV2View": {"id": f"V{self.views + 1}"}}}
        return {}


class SetupProjectTest(unittest.TestCase):
    def test_plan_changes_nothing(self):
        lines = worklog_setup.run("acme/notes-worklog", "Acme worklog", orgs=["acme"], source_repo="notes")
        self.assertIn("- view Timeline (roadmap, -status:done)", lines)
        self.assertIn("- field Org (single_select: acme)", lines)
        self.assertEqual(lines[-1], "Plan only: add --apply to make it.")

    def test_a_new_project_opens_on_the_timeline(self):
        fake = Fake()
        lines = worklog_setup.run("acme/notes-worklog", "Acme worklog", apply=True, orgs=["acme"], worklog=fake)
        made = next(c for c in fake.calls if "createProjectV2(" in c[1])
        self.assertEqual(made[2], {"o": "U1", "t": "Acme worklog", "r": "R1"})     # linked to the repo
        fields = [c[2] for c in fake.calls if "createProjectV2Field(" in c[1]]
        self.assertEqual([f["n"] for f in fields], ["Org", "Kind", "Source repo", "Date", "Done on", "Time", "Task ID"])
        self.assertEqual([o["name"] for o in fields[1]["s"]], ["Task", "Review"])
        self.assertIsNone(fields[3]["s"])                                           # a date field has no options
        updates = [c[2] for c in fake.calls if "updateProjectV2View(" in c[1]]
        self.assertEqual(updates[0], {"v": "V1", "n": "Timeline", "l": "ROADMAP_LAYOUT", "f": "-status:done"})
        self.assertEqual(len(updates), len(worklog_setup.VIEWS))
        self.assertIn('[worklog]\nrepo = "acme/notes-worklog"\nproject = 7', lines)
        self.assertTrue(any("Date fields: Date" in line for line in lines))

    def test_a_copy_keeps_the_views_of_the_source(self):
        fake = Fake()
        lines = worklog_setup.run("acme/notes-worklog", "Acme worklog", source=1, apply=True, worklog=fake)
        self.assertEqual([c[0] for c in fake.calls], ["query", "query", "copyProjectV2", "linkProjectV2ToRepository"])
        self.assertIn("Copied project 1 to project 8, linked to acme/notes-worklog.", lines)

    def test_the_repo_needs_an_owner(self):
        with self.assertRaises(SystemExit):
            worklog_setup.run("notes-worklog")


if __name__ == "__main__":
    unittest.main()
