"""`scrat tasks setup-project --repo OWNER/NAME [--title T] [--from N] [--apply]`: make the GitHub Project of the
worklog.

Without --apply it prints the plan and changes nothing. With --apply:
- --from N: copyProjectV2 copies project N of the same owner (such as an older worklog project): its fields, their
  options and its views, with the date field of its Timeline view. No items.
- Else: createProjectV2 with the fields of the worklog (FIELDS) and its views (VIEWS). The first view opens by
  default: "Timeline", the roadmap layout with the open work (-status:done). GitHub sets the date field of a
  Timeline in the web UI only, so the report names that one step: Date fields, then Date.
- The project is linked to the repo of the issues, so it shows in that repo.
- The report gives the [worklog] table for scrat.toml.
"""
from . import worklog as wl

COLORS = ("BLUE", "GREEN", "YELLOW", "ORANGE", "RED", "PINK", "PURPLE", "GRAY")
VIEWS = [("Timeline", "ROADMAP_LAYOUT", "-status:done"),            # the first view: it opens by default
         ("Review queue", "TABLE_LAYOUT", "kind:Review is:open"),
         ("Finished", "TABLE_LAYOUT", "is:closed"),
         ("Board", "BOARD_LAYOUT", "is:open"),
         ("Today", "TABLE_LAYOUT", "date:@today is:open"),
         ("Docs reviews due", "TABLE_LAYOUT", "label:docs-review-due")]


def fields(orgs, source_repo):
    """[(name, data type, options)] of the worklog fields. scrat adds a select option later when it needs one."""
    return [("Org", "SINGLE_SELECT", list(orgs) or ["personal"]),
            ("Kind", "SINGLE_SELECT", ["Task", "Review"]),
            ("Source repo", "SINGLE_SELECT", [source_repo]),
            ("Date", "DATE", []), ("Done on", "DATE", []), ("Time", "TEXT", []), ("Task ID", "TEXT", [])]


def plan(repo, title, source=None, orgs=(), source_repo="notes"):
    lines = [f"Project \"{title}\" of {repo.split('/')[0]}, linked to {repo}:"]
    if source:
        lines.append(f"- a copy of project {source}: its fields, options and views (no items)")
    else:
        lines += [f"- field {name} ({kind.lower()}" + (f": {', '.join(options)}" if options else "") + ")"
                  for name, kind, options in fields(orgs, source_repo)]
        lines += [f"- view {name} ({layout.split('_')[0].lower()}, {query})" for name, layout, query in VIEWS]
    return lines


def options_input(names):
    return [{"name": name, "color": COLORS[i % len(COLORS)], "description": ""} for i, name in enumerate(names)]


def create(worklog, repo, title, source=None, orgs=(), source_repo="notes"):
    """Make the project. Returns (number, report lines)."""
    owner, name = repo.split("/", 1)
    ids = worklog.graphql("query($o: String!, $n: String!) { repositoryOwner(login: $o) { id } "
                          "repository(owner: $o, name: $n) { id } }", o=owner, n=name)
    owner_id, repo_id = ids["repositoryOwner"]["id"], ids["repository"]["id"]
    if source:
        source_id = worklog.graphql("query($o: String!, $n: Int!) { repositoryOwner(login: $o) { "
                                    "... on ProjectV2Owner { projectV2(number: $n) { id } } } }",
                                    o=owner, n=int(source))["repositoryOwner"]["projectV2"]["id"]
        made = worklog.graphql("mutation($o: ID!, $p: ID!, $t: String!) { copyProjectV2(input: {ownerId: $o, "
                               "projectId: $p, title: $t, includeDraftIssues: false}) { projectV2 { id number } } }",
                               o=owner_id, p=source_id, t=title)["copyProjectV2"]["projectV2"]
        worklog.graphql("mutation($p: ID!, $r: ID!) { linkProjectV2ToRepository(input: {projectId: $p, "
                        "repositoryId: $r}) { repository { id } } }", p=made["id"], r=repo_id)
        return made["number"], [f"Copied project {source} to project {made['number']}, linked to {repo}."]
    made = worklog.graphql("mutation($o: ID!, $t: String!, $r: ID!) { createProjectV2(input: {ownerId: $o, title: $t, "
                           "repositoryId: $r}) { projectV2 { id number views(first: 5) { nodes { id } } } } }",
                           o=owner_id, t=title, r=repo_id)["createProjectV2"]["projectV2"]
    for field, kind, options in fields(orgs, source_repo):
        worklog.graphql("mutation($p: ID!, $n: String!, $k: ProjectV2CustomFieldType!, "
                        "$s: [ProjectV2SingleSelectFieldOptionInput!]) { createProjectV2Field(input: {projectId: $p, "
                        "dataType: $k, name: $n, singleSelectOptions: $s}) { clientMutationId } }",
                        p=made["id"], n=field, k=kind, s=options_input(options) if options else None)
    first = (made["views"]["nodes"] or [None])[0]
    for i, (view, layout, query) in enumerate(VIEWS):
        if i == 0 and first:                          # the default view of a new project becomes the Timeline
            view_id = first["id"]
        else:
            view_id = worklog.graphql("mutation($p: ID!, $n: String!, $l: ProjectV2ViewLayout!) { createProjectV2View("
                                      "input: {projectId: $p, name: $n, layout: $l}) { projectV2View { id } } }",
                                      p=made["id"], n=view, l=layout)["createProjectV2View"]["projectV2View"]["id"]
        worklog.graphql("mutation($v: ID!, $n: String!, $l: ProjectV2ViewLayout!, $f: String!) { updateProjectV2View("
                        "input: {viewId: $v, name: $n, layout: $l, filter: $f}) { clientMutationId } }",
                        v=view_id, n=view, l=layout, f=query)
    return made["number"], [f"Made project {made['number']} with {len(VIEWS)} views, linked to {repo}.",
                            "One step in the web UI: open the Timeline view, then Date fields: Date. GitHub sets the "
                            "date field of a Timeline in the web UI only."]


def run(repo, title="Worklog", source=None, apply=False, orgs=(), source_repo="notes", worklog=None):
    """The report lines."""
    if "/" not in repo:
        raise SystemExit("Give --repo as OWNER/NAME: the private repo of the worklog issues.")
    lines = plan(repo, title, source, orgs, source_repo)
    if not apply:
        return lines + ["Plan only: add --apply to make it."]
    worklog = worklog or wl.Worklog(repo.split("/")[0], 0, repo)
    number, made = create(worklog, repo, title, source, orgs, source_repo)
    return lines + made + ["Add this to scrat.toml, and worklog = true to each org that uses it:",
                           f'[worklog]\nrepo = "{repo}"\nproject = {number}']
