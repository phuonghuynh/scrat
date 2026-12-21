"""The GitHub worklog, step 2 of the task calendar: one issue for each task, in one GitHub Project.

GitHub is the source of truth. `pull` writes the month files of each worklog org as a read copy in the
calendar_md format, so the start hook reads files only. All GitHub calls go through the `gh` CLI, so this
module uses the standard library only.
"""
from dataclasses import dataclass
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from . import calendar_md as cal
from . import repo_map

PULL_EVERY = 600            # seconds: the start hook starts a background pull when the last one is older
STALE_AFTER = 86400         # seconds: the start hook shows the time of an older copy
REVIEW_PREFIX = "Board review:"
DOCS_LABEL = "docs-review-due"          # a closed review task whose proposal is still Live (record technical/0012)
MARKER = "[scrat]"                      # the start of each comment that the sync writes; other comments are people's
MARKERS = (MARKER, "[agent-memory]")     # the older marker counts too
AGENT_TODO = "agent-todo"               # a person asks an agent to do what the comments say (record technical/0014)
CHECKED = f"{MARKER} Checked:"          # the findings of a review that did not pass (scrat tasks note)
# an agent handled the comments before it
HANDLED = tuple(f"{m} {kind}" for m in MARKERS for kind in ("Done", "Review done", "Checked"))
EXCERPT = 600                           # characters of a comment kept in the closed-comments state file
TASK_IN_BODY = re.compile(r"Task ID: `(t-[0-9a-z]{4})`")
REPO_IN_BODY = re.compile(r"Source repo: `([^`]+)`")
CLOCK = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
TASK_ID = re.compile(r"t-[0-9a-z]{4}")
NOT_DONE_REASONS = ("NOT_PLANNED", "DUPLICATE")      # a closed issue with these reasons leaves the copy

ITEMS_QUERY = """
query($owner: String!, $number: Int!, $after: String) {
  repositoryOwner(login: $owner) { ... on ProjectV2Owner { projectV2(number: $number) {
    id
    fields(first: 50) { nodes {
      ... on ProjectV2FieldCommon { id name dataType }
      ... on ProjectV2SingleSelectField { options { id name color description } } } }
    items(first: 100, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes {
        id isArchived
        content { __typename
          ... on Issue { id number title state stateReason closedAt repository { nameWithOwner } }
          ... on DraftIssue { id title } }
        fieldValues(first: 20) { nodes {
          ... on ProjectV2ItemFieldTextValue { text field { ... on ProjectV2FieldCommon { name } } }
          ... on ProjectV2ItemFieldDateValue { date field { ... on ProjectV2FieldCommon { name } } }
          ... on ProjectV2ItemFieldSingleSelectValue { name field { ... on ProjectV2FieldCommon { name } } }
        } } } } } } }
}"""

OPTIONS_MUTATION = """
mutation($f: ID!, $o: [ProjectV2SingleSelectFieldOptionInput!]!) {
  updateProjectV2Field(input: {fieldId: $f, singleSelectOptions: $o}) {
    projectV2Field { ... on ProjectV2SingleSelectField { options { id name color description } } } }
}"""


class GhError(RuntimeError):
    pass


def run_gh(args, stdin=None):
    try:
        out = subprocess.run(["gh", *args], input=stdin, capture_output=True, text=True, timeout=60)
    except FileNotFoundError as error:
        raise GhError("the gh CLI is not installed") from error
    if out.returncode != 0:
        raise GhError((out.stderr or out.stdout).strip() or f"gh {args[0]} failed")
    return out.stdout


@dataclass
class Settings:
    owner: str
    number: int
    repo: str               # owner/name of the worklog repo
    orgs: dict              # org key -> calendar folder (the read copy)


def settings(cfg, root=repo_map.ROOT):
    """The worklog settings of the merged map, or None when no org uses the worklog."""
    table = cfg.get("worklog") or {}
    orgs = {key: root / org["calendar"] for key, org in cfg.get("orgs", {}).items()
            if org.get("worklog") and org.get("calendar")}
    if not orgs or not table.get("repo") or not table.get("project"):
        return None
    return Settings(table["repo"].split("/")[0], int(table["project"]), table["repo"], orgs)


@dataclass
class Field:
    id: str
    name: str
    type: str
    options: list


@dataclass
class Item:
    id: str
    content: str            # Issue or DraftIssue
    number: int | None
    title: str
    closed: bool
    reason: str | None
    closed_on: date | None
    values: dict            # field name -> text, ISO date or option name


def local_day(stamp):
    return datetime.fromisoformat(stamp).astimezone().date() if stamp else None


def parse_item(node, repo=None):
    """The item of a project node, or None (archived, or not an issue or a draft). An issue of another repo than
    `repo` (such as the closed history in an older worklog repo) gets no number: each command acts by number in
    `repo`, so the number of another repo would name the wrong issue."""
    content = node.get("content") or {}
    if node.get("isArchived") or content.get("__typename") not in ("Issue", "DraftIssue"):
        return None
    values = {}
    for value in node["fieldValues"]["nodes"]:
        name = (value.get("field") or {}).get("name")
        if name:
            values[name] = value.get("text") or value.get("date") or value.get("name")
    number = content.get("number")
    where = ((content.get("repository") or {}).get("nameWithOwner") or "").lower()
    if repo and where and where != repo.lower():
        number = None
    return Item(node["id"], content["__typename"], number, content.get("title") or "",
                content.get("state") == "CLOSED", content.get("stateReason"), local_day(content.get("closedAt")),
                values)


def is_done(item):
    if item.content == "Issue":
        return item.closed and item.reason not in NOT_DONE_REASONS
    return item.values.get("Status") == "Done"


def repairs(item, today, used):
    """Field values (None clears) that make one item complete. A new task ID goes into `used`."""
    values, fix = item.values, {}
    if item.closed and item.reason in NOT_DONE_REASONS:
        return fix
    if not TASK_ID.fullmatch(values.get("Task ID") or ""):
        fix["Task ID"] = cal.new_id(used)
        used.add(fix["Task ID"])
    if item.content == "Issue" and item.closed and values.get("Status") != "Done":
        fix["Status"] = "Done"
    if item.content == "Issue" and not item.closed and item.reason == "REOPENED" and values.get("Status") == "Done":
        fix["Status"] = "Todo"                       # reopened on GitHub: open again here too
        if values.get("Done on"):
            fix["Done on"] = None
    if is_done(item) and not values.get("Done on"):
        fix["Done on"] = (item.closed_on or today).isoformat()
    return fix


def to_task(item, folder, today):
    """The read-copy task of an item; None for an item closed as not planned."""
    if item.closed and item.reason in NOT_DONE_REASONS:
        return None
    values, done = item.values, is_done(item)
    day = date.fromisoformat(values["Date"]) if values.get("Date") else None
    done_on = date.fromisoformat(values["Done on"]) if done and values.get("Done on") else None
    clock = values.get("Time") if CLOCK.fullmatch(values.get("Time") or "") else None
    repo = re.sub(r"[^A-Za-z0-9._-]", "-", values.get("Source repo") or "worklog")
    text = " ".join(item.title.replace("`", "'").split()) or "(no title)"
    month = cal.month_of(day or done_on, today)
    return cal.Task(values["Task ID"], done, day, clock, repo, text, done_on, Path(folder) / f"{month}.md")


def write_copy(folder, org, pairs):
    """Write the month files of one org from (item, task) pairs. Returns the changed paths."""
    folder = Path(folder)
    months = {}
    for item, task in sorted(pairs, key=lambda p: (p[1].time or "", p[0].number or 10**9, p[1].id)):
        months.setdefault(task.file.stem, {}).setdefault(cal.day_heading(task.day), []).append(task.line())
    folder.mkdir(parents=True, exist_ok=True)
    changed = []
    for month, sections in sorted(months.items()):
        text = cal.render(cal.prelude(org, month), sections)
        path = folder / f"{month}.md"
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, path)                       # the start hook never reads half a file
            changed.append(path)
    for path in sorted(folder.glob("*.md")):
        if cal.FILE.match(path.name) and path.stem not in months:
            path.unlink()
            changed.append(path)
    return changed


def issue_body(task_id, org, repo, link=None):
    lines = [f"Task ID: `{task_id}`", f"Org: {org}", f"Source repo: `{repo}`"]
    if link:
        lines.append(f"Proposal: {link}")
    lines += ["", "The project fields are the record: Date, Time, Status and Done on. "
              "scrat writes them, and `scrat tasks pull` copies them to Markdown."]
    return "\n".join(lines) + "\n"


class Worklog:
    def __init__(self, owner, number, repo, gh=run_gh):
        self.owner, self.number, self.repo, self.gh = owner, number, repo, gh
        self.project_id, self.fields, self.items = None, {}, []

    def graphql(self, query, **variables):
        reply = json.loads(self.gh(["api", "graphql", "--input", "-"],
                                   json.dumps({"query": query, "variables": variables})))
        if reply.get("errors"):
            raise GhError("; ".join(error.get("message", "?") for error in reply["errors"]))
        return reply["data"]

    def load(self):
        self.items, after = [], None
        while True:
            data = self.graphql(ITEMS_QUERY, owner=self.owner, number=self.number, after=after)
            project = (data.get("repositoryOwner") or {}).get("projectV2")
            if not project:
                raise GhError(f"no project {self.number} of {self.owner}")
            self.project_id = project["id"]
            self.fields = {f["name"]: Field(f["id"], f["name"], f.get("dataType"), f.get("options") or [])
                           for f in project["fields"]["nodes"] if f.get("id")}
            self.items += [item for item in (parse_item(n, self.repo) for n in project["items"]["nodes"]) if item]
            page = project["items"]["pageInfo"]
            if not page["hasNextPage"]:
                return self
            after = page["endCursor"]

    def task_ids(self):
        return {item.values.get("Task ID") for item in self.items if item.values.get("Task ID")}

    def labeled(self, label):
        """{task ID: (issue number, source repo)} of the issues with a label, open or closed."""
        out = self.gh(["issue", "list", "-R", self.repo, "--label", label, "--state", "all", "--limit", "300",
                       "--json", "number,body"])
        found = {}
        for issue in json.loads(out or "[]"):
            task, repo = TASK_IN_BODY.search(issue.get("body") or ""), REPO_IN_BODY.search(issue.get("body") or "")
            if task:
                found[task.group(1)] = (issue["number"], repo.group(1) if repo else None)
        return found

    def labeled_issues(self, label):
        """[{number, title, repo, task, state}] of the issues with a label, open or closed."""
        out = self.gh(["issue", "list", "-R", self.repo, "--label", label, "--state", "all", "--limit", "300",
                       "--json", "number,title,body,state"])
        found = []
        for issue in json.loads(out or "[]"):
            body = issue.get("body") or ""
            task, repo = TASK_IN_BODY.search(body), REPO_IN_BODY.search(body)
            found.append({"number": issue["number"], "title": issue.get("title") or "", "state": issue.get("state"),
                          "repo": repo.group(1) if repo else None, "task": task.group(1) if task else None})
        return found

    def closed_commented(self, since, people):
        """[{number, title, repo, task, state, closed, labels, comments}] of the issues closed on or after `since` with
        a comment of `people` after the last HANDLED comment (proposal 202612191124-review-todo, D9). comments: the
        last 3 of them as [author, day, excerpt]. One gh call."""
        out = self.gh(["issue", "list", "-R", self.repo, "--state", "closed", "--search",
                       f"closed:>={since.isoformat()} comments:>0", "--limit", "300", "--json",
                       "number,title,body,state,closedAt,labels,comments"])
        found = []
        for issue in json.loads(out or "[]"):
            fresh = new_comments(issue.get("comments") or [], people)
            if not fresh:
                continue
            body = issue.get("body") or ""
            task, repo = TASK_IN_BODY.search(body), REPO_IN_BODY.search(body)
            found.append({"number": issue["number"], "title": issue.get("title") or "", "state": issue.get("state"),
                          "repo": repo.group(1) if repo else None, "task": task.group(1) if task else None,
                          "closed": str(issue.get("closedAt") or "")[:10],
                          "labels": sorted(label.get("name", "") for label in issue.get("labels") or []),
                          "comments": [[a, d, " ".join(b.split())[:EXCERPT]] for a, d, b in fresh[-3:]]})
        return found

    def issue(self, number):
        """{number, title, state, task, labels, comments} of one issue. comments: [(author, created at, body)], the
        comments of the sync included."""
        out = json.loads(self.gh(["issue", "view", str(number), "-R", self.repo, "--json",
                                  "number,title,state,body,labels,comments"]) or "{}")
        task = TASK_IN_BODY.search(out.get("body") or "")
        return {"number": out.get("number", number), "title": out.get("title") or "", "state": out.get("state"),
                "task": task.group(1) if task else None,
                "labels": {label.get("name", "") for label in out.get("labels") or []},
                "comments": [((c.get("author") or {}).get("login", "?"), str(c.get("createdAt", "")),
                              c.get("body") or "") for c in out.get("comments") or []]}

    def labels(self, number):
        """The label names of one issue."""
        out = json.loads(self.gh(["issue", "view", str(number), "-R", self.repo, "--json", "labels"]) or "{}")
        return {label.get("name", "") for label in out.get("labels") or []}

    def ensure_label(self, label, color, description):
        try:
            self.gh(["label", "create", label, "-R", self.repo, "--color", color, "--description", description])
        except GhError as error:
            if "already exists" not in str(error):
                raise

    def mark(self, number, label, add, comment):
        """Add or remove a label of an issue, with a comment that says why."""
        self.gh(["issue", "edit", str(number), "-R", self.repo, "--add-label" if add else "--remove-label", label])
        self.gh(["issue", "comment", str(number), "-R", self.repo, "--body", comment])

    def comments(self, number, with_body=False):
        """[(author, created day, body)] of the comments of an issue that a person wrote (no MARKER). with_body: the
        issue body first, as the comment of its author."""
        out = json.loads(self.gh(["issue", "view", str(number), "-R", self.repo, "--json",
                                  "comments,body,author,createdAt"]) or "{}")
        found = [((out.get("author") or {}).get("login", "?"), str(out.get("createdAt", ""))[:10],
                  out.get("body") or "")] if with_body else []
        return found + [((c.get("author") or {}).get("login", "?"), str(c.get("createdAt", ""))[:10],
                         c.get("body") or "") for c in out.get("comments", [])
                        if not (c.get("body") or "").startswith(MARKERS)]

    def find(self, task_id):
        item = next((i for i in self.items if i.values.get("Task ID") == task_id), None)
        if item is None:
            raise GhError(f"No task {task_id} in the worklog")
        return item

    def option(self, field, name):
        """The ID of a single-select option; a new option is added with the IDs of the others kept."""
        for option in field.options:
            if option["name"] == name:
                return option["id"]
        keep = [{"id": o["id"], "name": o["name"], "color": o.get("color") or "GRAY",
                 "description": o.get("description") or ""} for o in field.options]
        data = self.graphql(OPTIONS_MUTATION, f=field.id, o=keep + [{"name": name, "color": "GRAY", "description": ""}])
        field.options = data["updateProjectV2Field"]["projectV2Field"]["options"]
        return next(o["id"] for o in field.options if o["name"] == name)

    def set_fields(self, item_id, values):
        """Set the project fields of one item in one GraphQL call. A None value clears the field."""
        if not values:
            return
        decl, parts, variables = ["$p: ID!", "$i: ID!"], [], {"p": self.project_id, "i": item_id}
        for n, (name, value) in enumerate(values.items()):
            field = self.fields.get(name)
            if field is None:
                raise GhError(f"the project has no field '{name}'")
            target = f'projectId: $p, itemId: $i, fieldId: "{field.id}"'
            if value is None:
                parts.append(f"c{n}: clearProjectV2ItemFieldValue(input: {{{target}}}) {{ clientMutationId }}")
                continue
            kind = {"SINGLE_SELECT": "singleSelectOptionId", "DATE": "date"}.get(field.type, "text")
            variables[f"v{n}"] = {kind: self.option(field, value) if kind == "singleSelectOptionId" else value}
            decl.append(f"$v{n}: ProjectV2FieldValue!")
            parts.append(f"u{n}: updateProjectV2ItemFieldValue(input: {{{target}, value: $v{n}}}) {{ clientMutationId }}")
        self.graphql(f"mutation({', '.join(decl)}) {{ {' '.join(parts)} }}", **variables)

    def create(self, task, org, kind, link=None):
        """A new issue for a task, added to the project with all its fields. Returns the issue URL."""
        url = self.gh(["issue", "create", "-R", self.repo, "--title", task.text, "--body-file", "-"],
                      issue_body(task.id, org, task.repo, link)).strip().splitlines()[-1]
        added = self.gh(["project", "item-add", str(self.number), "--owner", self.owner, "--url", url,
                         "--format", "json"])
        if task.done:                                   # close first: see close()
            self.close(url.rstrip("/").rsplit("/", 1)[-1])
        values = {"Status": "Done" if task.done else "Todo", "Org": org, "Source repo": task.repo, "Kind": kind,
                  "Task ID": task.id, "Date": task.day.isoformat() if task.day else None, "Time": task.time,
                  "Done on": task.done_on.isoformat() if task.done and task.done_on else None}
        self.set_fields(json.loads(added)["id"], {k: v for k, v in values.items() if v is not None})
        return url

    def close(self, number, comment=None):
        """Close an issue as completed. The project's built-in "Auto-close issue" workflow also closes an issue
        when its Status becomes Done, so an issue that is already closed is not an error. A comment goes in first:
        the worklog's workflow reads it (a review task that an agent closes is not a docs review due)."""
        try:
            self.gh(["issue", "close", str(number), "-R", self.repo, "--reason", "completed",
                     *(["--comment", comment] if comment else [])])
        except GhError:
            state = self.gh(["issue", "view", str(number), "-R", self.repo, "--json", "state", "--jq", ".state"])
            if state.strip() != "CLOSED":
                raise

    def done(self, task_id, on):
        item = self.find(task_id)
        if item.content == "Issue" and not item.closed and item.number is None:
            raise GhError(f"Task {task_id} is an issue of another repo than {self.repo}: close it there by hand")
        if item.content == "Issue" and not item.closed:
            review = item.title.startswith(REVIEW_PREFIX)
            self.close(item.number, f"{MARKER} Review done: the proposal left the Live table of its board."
                       if review else None)
        self.set_fields(item.id, {"Status": "Done", "Done on": on.isoformat()})

    def move(self, task_id, day, clock=False):
        """Set the Date (None clears it), and the Time unless clock is False (None clears it)."""
        values = {"Date": day.isoformat() if day else None}
        if clock is not False:
            values["Time"] = clock
        self.set_fields(self.find(task_id).id, values)


def pull(worklog, orgs, today):
    """Read the project, repair incomplete items, and write the read copy of each org.

    Returns (changed paths, problems, item count)."""
    worklog.load()
    used, problems, pairs = worklog.task_ids(), [], {org: [] for org in orgs}
    for item in worklog.items:
        fix = repairs(item, today, used)
        if fix:
            worklog.set_fields(item.id, fix)
            for name, value in fix.items():
                if value is None:
                    item.values.pop(name, None)
                else:
                    item.values[name] = value
        org = item.values.get("Org")
        if org not in orgs:
            problems.append(f"worklog item #{item.number or item.id}: the Org '{org}' is not a worklog org")
            continue
        task = to_task(item, orgs[org], today)
        if task:
            pairs[org].append((item, task))
    changed = []
    for org, folder in orgs.items():
        if not pairs[org] and cal.load(folder)[0]:      # an empty or wrong project never clears a copy
            problems.append(f"the worklog has no item of the org {org}: the copy in {folder} is kept")
            continue
        changed += write_copy(folder, org, pairs[org])
    return changed, problems, len(worklog.items)


def proposal_link(cfg, repo, text):
    """The GitHub link of the proposal that a 'Board review: <title>' task names, or None."""
    title = text[len(REVIEW_PREFIX):].strip() if text.startswith(REVIEW_PREFIX) else ""
    docs = cfg.get("docs", {}).get(f"{repo}-docs")
    if not title or not docs:
        return None
    checkout = Path(cfg.get("work_root", Path.home())).expanduser() / docs
    board = checkout / "proposals" / "index.md"
    if not board.is_file():
        return None
    for label, target in re.findall(r"\[([^\]]+)\]\(([^)\s]+/proposal\.md)\)", board.read_text(encoding="utf-8")):
        if label == title or (title.endswith("…") and label.startswith(title[:-1].rstrip())):
            remote = repo_map.remote_key(checkout)
            return f"https://{remote}/blob/HEAD/proposals/{target.removeprefix('./')}" if remote else None
    return None


def migrate(worklog, org, folder, cfg, dry_run=False, pause=1.0, log=print):
    """One issue for each task of the org's month files that the worklog does not have. Returns the count."""
    tasks, problems = cal.load(folder)
    if problems:
        raise GhError("Fix the calendar first (scrat tasks check):\n" + "\n".join(problems))
    have = worklog.load().task_ids()
    todo = [task for task in tasks if task.id not in have]
    for task in todo:
        kind = "Review" if task.text.startswith(REVIEW_PREFIX) else "Task"
        link = proposal_link(cfg, task.repo, task.text) if kind == "Review" else None
        if dry_run:
            log(f"would add: {task.line()}" + (f"  ({link})" if link else ""))
            continue
        log(f"added {worklog.create(task, org, kind, link)}: {task.id}")
        time.sleep(pause)                               # stay far below the GitHub content rate limits
    return len(todo)


# The pull stamp: one small JSON file on the device, outside the repo.

def new_comments(comments, people):
    """[(author, day, body)] of the comments of `people` after the last HANDLED comment. comments: the gh JSON list."""
    body = lambda c: c.get("body") or ""
    last = max((str(c.get("createdAt", "")) for c in comments if body(c).startswith(HANDLED)), default="")
    return [((c.get("author") or {}).get("login", "?"), str(c.get("createdAt", ""))[:10], body(c)) for c in comments
            if not body(c).startswith(MARKERS) and (c.get("author") or {}).get("login") in people
            and str(c.get("createdAt", "")) > last]


def state_dir():
    return Path(os.environ.get("SCRAT_STATE_DIR") or Path.home() / ".claude" / "state" / "tasks")


def read_stamp():
    try:
        return json.loads((state_dir() / "worklog-pull.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_stamp(**fields):
    path = state_dir() / "worklog-pull.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps({**read_stamp(), **fields}), encoding="utf-8")
    os.replace(tmp, path)


def start_background_pull(home, now=None):
    """Start `scrat tasks pull --quiet` in the background when the last start is old. Never waits."""
    now = now or time.time()
    if os.environ.get("SCRAT_NO_PULL") or now - read_stamp().get("started", 0) < PULL_EVERY:
        return False
    write_stamp(started=now)
    detach = {"creationflags": 0x00000008 | 0x00000200} if os.name == "nt" else {"start_new_session": True}
    subprocess.Popen([sys.executable, "-m", "scrat", "--home", str(home), "tasks", "pull", "--quiet"], cwd=str(home),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **detach)
    return True


def copy_note(now=None, cli="scrat tasks"):
    """One line for the start hook when the last pull failed or the copy is old; else None. cli: the tasks command
    that the line names."""
    now, stamp = now or time.time(), read_stamp()
    if stamp.get("ok") is False:
        return f"The last worklog pull failed ({str(stamp.get('error', ''))[:150]}). Run {cli} pull."
    if stamp.get("pulled") and now - stamp["pulled"] > STALE_AFTER:
        return f"The task copy is from {datetime.fromtimestamp(stamp['pulled']):%Y-%m-%d %H:%M}. Run {cli} pull."
    return None
