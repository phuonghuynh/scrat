# Set up scrat

This file is for the coding agent that sets up scrat for a user. Do the steps in order. Each step ends with a
check. When a check fails, stop, show the output to the user, and ask what to do.

## Rules

- Ask the user before you create a repo, install a tool, or change a file outside the notes repo. Claude Code
  settings are outside the notes repo.
- Never print, copy or log a secret value: a token, a key or a password.
- Never make the notes repo public. If it is public, stop and tell the user.
- A login opens a browser. The user does it: ask the user to run the command in a terminal. In Claude Code, the
  user can type `! <command>`.
- On Windows, use Git Bash.
- Run each `scrat` command from inside the notes repo folder, or put `--home <notes folder>` after `scrat`.

## 1. Tools

scrat needs `git`, `uv`, `gh` (GitHub CLI), `docker` and `claude` (Claude Code). Find each one:

```sh
git --version; uv --version; gh --version; docker --version; claude --version
```

Install a missing tool only after the user agrees:

| Tool | macOS (Homebrew) | Windows (winget) | Other |
| --- | --- | --- | --- |
| git | `brew install git` | `winget install --id Git.Git -e` | https://git-scm.com/downloads |
| uv | `brew install uv` | `winget install --id astral-sh.uv -e` | https://docs.astral.sh/uv/getting-started/installation/ |
| gh | `brew install gh` | `winget install --id GitHub.cli -e` | https://cli.github.com/ |
| docker | `brew install --cask docker-desktop` | `winget install --id Docker.DockerDesktop -e` | https://docs.docker.com/get-docker/ |

After a winget install, open a new terminal. Then:

- `gh auth status` must show a login. If not, the user runs `gh auth login`.
- `docker info` must work. If not, the user starts Docker Desktop (on Windows: Linux containers, the default).

Check: all five commands work, `gh auth status` shows a login, and `docker info` works.

## 2. Install scrat

scrat is not on PyPI or npm. Install it from this repo only, at the latest release tag:

```sh
git ls-remote --tags --refs https://github.com/phuonghuynh/scrat.git 'v*'
uv tool install git+https://github.com/phuonghuynh/scrat@vX.Y.Z
```

- Use the highest version of the tag list. If the list is empty, stop and ask the user.
- If git asks for a login, run `gh auth setup-git`, then try again.
- If the shell does not find `scrat`, run `uv tool update-shell` and open a new terminal. Until then, use the full
  path: `~/.local/bin/scrat`.

Check: `scrat --version` shows the version of the tag, and `scrat doctor tools` passes.

## 3. The notes repo

The notes repo is a private git repo of the user: Markdown notes, the config and the logs. Ask the user if a scrat
notes repo exists already, for example from another device.

- A new notes repo. Ask for the folder (default `~/agent-memory`) and the GitHub repo (default
  `<user>/agent-memory`; `gh api user -q .login` gives the user). Tell the user that the repo is private. Then:

  ```sh
  scrat init <folder> --repo <user>/<name>
  ```

  `scrat init` writes `scrat.toml`, `scrat.local.toml`, an empty `knowledge/` folder and two skills in `agents/`.
  It makes the private GitHub repo and pushes the first commit.
- An existing notes repo. Clone it: `gh repo clone <owner>/<name> <folder>`.

Then go into the folder: `cd <folder>`. With a folder other than `~/agent-memory`, the commands outside this folder
need `--home <folder>`.

Check: `gh repo view <owner>/<name> --json visibility -q .visibility` prints `PRIVATE`, and `scrat doctor config`
passes.

## 4. The repos to trace

scrat traces a source repo when the config gives it an org. A traced repo gets its tasks at session start and the
finish check (the agent logs the work before the reply ends). An org key names a task calendar in `scrat.toml`.

- `scrat.toml` is in git: the same on each device. `scrat.local.toml` is for this device only: git ignores it.
- `scrat init --repo` adds the rule `"github.com/<user>" = "personal"` to `[remotes]`: the GitHub repos of the user
  are traced in the org `personal`.
- Ask the user about the other repos on this device:
  - The repos of another owner, such as an employer: add `"github.com/<owner>" = "<org>"` to `[remotes]`, and a
    table `[orgs.<org>]` with `calendar = "knowledge/tasks/<org>"`.
  - The repos to leave out: `"github.com/<owner>" = "skip"`.
  - All other repos: `unmatched = "personal"` in `scrat.local.toml`. With no rule, a repo is not traced.
- `work_root` in `scrat.local.toml` is the folder that holds the source repos. `scrat init` sets the parent folder of
  the notes repo. Ask the user, and change it if it is not correct. A clone has no `scrat.local.toml`: make it with
  two lines, `work_root = "<folder>"` and `device = "<a short name for this device>"`.

Check: in a source repo folder of the user, `scrat --home <notes folder> tasks list` prints a line that names the
org, such as `Other repos of personal: 0 open today, 0 overdue.` It does not print "No org for this folder".

## 5. Search

```sh
scrat memory up --client claude
```

This starts Basic Memory and PostgreSQL in Docker, indexes `knowledge/`, and adds the MCP server `basic-memory` to
Claude Code. Use `--client both` when the user also uses Codex. The first run downloads the images and the
embedding model: some minutes. If another `basic-memory` MCP server exists, the command stops: ask the user.

Check: `scrat doctor memory` passes, and `scrat memory test` ends with no error.

## 6. Hooks and agent files

```sh
scrat install
```

This is a preview: it changes nothing. Show its lines to the user: the hooks and `SCRAT_HOME` for
`~/.claude/settings.json`, the links of the skills (`scrat-worklog`, `scrat-docs`, `scrat-fix-notes`), and the
recall rule for the global rules. When the user agrees, run:

```sh
scrat install --apply
```

- The install makes a backup of `settings.json` first (`settings.json.scrat.bak`). It keeps all other hooks.
- `SCRAT_HOME` in the `env` of `settings.json` names the notes repo: each `scrat` command of the agent then finds
  it from any folder.
- A skill that differs from the copy in `agents/` is not replaced. Add `--replace` only when the user agrees: the
  old copy goes to `~/.claude/scrat-backup/`.

Check: `scrat doctor hooks` passes.

## 7. Optional parts

Do these only when the user asks.

### A worklog on GitHub

The tasks stay in Markdown files under `knowledge/tasks/` by default. A worklog keeps them as issues in a GitHub
Project: the user sees them in GitHub, and each device reads a Markdown copy.

1. The user runs `gh auth refresh -s project`: `gh` needs the `project` scope.
2. Make a private repo for the issues: `gh repo create <user>/worklog --private`.
3. Make the project, and keep its number N: `gh project create --owner "@me" --title "Worklog" --format json -q .number`.
4. Add the fields. A new project has the field `Status` with `Todo`, `In Progress` and `Done` already.

   ```sh
   gh project field-create N --owner "@me" --name "Org" --data-type SINGLE_SELECT --single-select-options "personal"
   gh project field-create N --owner "@me" --name "Kind" --data-type SINGLE_SELECT --single-select-options "Task,Review"
   gh project field-create N --owner "@me" --name "Source repo" --data-type SINGLE_SELECT --single-select-options "<notes repo name>"
   gh project field-create N --owner "@me" --name "Date" --data-type DATE
   gh project field-create N --owner "@me" --name "Done on" --data-type DATE
   gh project field-create N --owner "@me" --name "Time" --data-type TEXT
   gh project field-create N --owner "@me" --name "Task ID" --data-type TEXT
   ```

   scrat adds a new option of a select field when it needs one.
5. In `scrat.toml`, add `worklog = true` to `[orgs.personal]`, and this table:

   ```toml
   [worklog]
   repo = "<user>/worklog"
   project = N
   ```

6. If the Markdown calendar has tasks, `scrat tasks migrate` copies them to GitHub. Then run `scrat tasks pull`.

Check: `scrat tasks pull` ends with no error, and `scrat tasks list` works.

### Credentials for agents

`scrat creds run NAME -- CMD` gives the keys of a credential to one command. It needs `sops`, `age`, a private
secrets repo and the `[secrets]` table of `scrat.toml`. Read `scrat creds --help` with the user, and ask the user for
each value of the table. Never read, print or write a credential value. The user adds a credential in a terminal
with `scrat creds add`.

### The quality loop and the trace

The search tests, the judge and a self-hosted Langfuse give numbers about the memory. They need the search stack
of step 5. Do each part only when the user asks for it.

1. Search tests: write `eval/recall-cases.toml` in the notes repo with the user. One `[[case]]` table for each
   search that an agent makes:

   ```toml
   [[case]]
   id = "deploy-steps"                  # lower-case letters, digits and -; never reused
   request = "how do we deploy the api" # the words of an agent search
   must = ["acme/deploy.md"]            # note paths under knowledge/ that must be in the top 5
   good = []                            # notes that are good to find (optional)
   added = 2026-01-15                   # retired = YYYY-MM-DD when its notes go away
   ```

   Then `scrat eval --dry-run`. Without `--dry-run`, it adds one row to `eval/results.md`.
2. The judge: tell the user that the judge sends note text to Anthropic, and ask which channel. `claude-cli` uses
   the Claude Code login of the user: `scrat judge setup --channel claude-cli`. `claude-api` needs an Anthropic key
   and the extra: add `extras = ["quality"]` to `[kit]`, install again with
   `uv tool install --force "scrat[quality] @ git+https://github.com/phuonghuynh/scrat@vX.Y.Z"`, then
   `scrat creds run NAME -- scrat judge setup --channel claude-api --credential NAME`. The setup makes one test call
   and adds the gate candidates: the user labels each item of `eval/judge-gate.toml` as `ok`, `stale` or `wrong`,
   and `scrat judge gate` checks the judge.
3. Langfuse: the user adds a credential with the keys of `scrat trace --help` (`scrat creds add` in a terminal), and
   you set its name as `credential` in a `[trace]` table of `scrat.toml`. Then
   `scrat creds run NAME -- scrat trace up` and `scrat creds run NAME -- scrat trace export`. The UI is at
   http://localhost:3100.
4. Each week: `scrat creds run NAMES -- scrat quality weekly`, with the names of the judge and Langfuse credentials.
   With a worklog, the run adds its "Quality weekly" task, and `/scrat-worklog` runs it on its date.

Check: `scrat eval --dry-run` shows recall@5, and `scrat trace ps` lists the Langfuse containers.

## 8. Done

Run `scrat doctor` and show the result to the user. All checks must pass.

Then tell the user:

- Start a new Claude Code session: the hooks and the MCP server load at session start. Its first context starts
  with "Agent memory (scrat hooks)".
- At the first session of each day, each device pulls the notes repo and installs the hooks and the agent files
  again, and the scrat version that `[kit] version` of `scrat.toml` names. On Windows the sync cannot replace the
  running kit: the start hook gives the `uv tool install` command to run. `auto_sync = false` in `scrat.local.toml`
  stops this on one device. `scrat sync` does it at once.
- The notes are Markdown files in `knowledge/`. After a change of a note, commit and push the notes repo. A tool
  write updates the local notes only.

## Undo

```sh
scrat install --remove --apply     # takes the scrat hooks and the skill links out (backup first)
claude mcp remove basic-memory     # the MCP server
uv tool uninstall scrat
```

The recall rule stays in the global rules: remove it by hand. The search containers stay until
`docker compose -p scrat-memory down`. The notes repo stays.
