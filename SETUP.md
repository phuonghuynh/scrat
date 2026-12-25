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
- The home is `~/.scrat` (step 3). A home in another folder needs `--home <folder>` after `scrat`.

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

## 3. The scrat home

The home of scrat on this device is `~/.scrat` (Windows: `%USERPROFILE%\.scrat`), like `~/.claude` for Claude Code.
It holds the config, the notes, the agent files and the logs. One private GitHub repo shares it across devices: its
name is always `.scrat`, and its owner is the active gh login, the trust source.

1. Find the login: `gh api user -q .login`. Then find the repo: `gh repo view <login>/.scrat --json isPrivate`.
2. Ask the user one question with your question tool. Yes is the default:
   - When the repo exists (another device made it): "Clone your scrat repo <login>/.scrat into ~/.scrat?"
   - Else: "Create a new private repo to hold the scrat config? The name is .scrat and cannot change."
3. Yes: `scrat init --yes`. It clones the repo, or makes the home and the private repo and pushes the first commit.
   No: `scrat init --no-repo`, a home on this device only. `scrat init` with no flag asks the same question in a
   terminal of the user, and stops when there is no terminal.
4. A public repo is refused: stop and tell the user.

The commands find `~/.scrat` from any folder. A home in another folder needs `--home <folder>` after `scrat`, or the
variable `SCRAT_HOME`; `scrat install` (step 6) writes `SCRAT_HOME` into the Claude Code settings.

Check: `gh repo view <login>/.scrat --json visibility -q .visibility` prints `PRIVATE` (when the user chose a repo),
and `scrat doctor config` passes.

## 4. The repos to trace

scrat traces a source repo when the config gives it an org. A traced repo gets its tasks at session start and the
finish check (the agent logs the work before the reply ends). An org key names a task calendar in `scrat.toml`.

- `scrat.toml` is in git: the same on each device. `scrat.local.toml` is for this device only: git ignores it.
- `scrat init --yes` adds the rule `"github.com/<login>" = "personal"` to `[remotes]`: the GitHub repos of the
  user are traced in the org `personal`.
- `work_root` in `scrat.local.toml` is the folder that holds the source repos. `scrat init` sets the parent folder of
  the home. Ask the user for the folder of the source repos, and change it. A clone has no `scrat.local.toml`:
  make it with two lines, `work_root = "<folder>"` and `device = "<a short name for this device>"`.
- `scrat org list` shows each GitHub owner with a checkout under `work_root`. Ask the user about each owner with "no
  answer":
  - Manage it: ask where its docs live, then run
    `scrat org add <org> --owner <owner> --folder <folder> [--docs <GitHub owner>]`. With no `--docs`, the docs stay in
    the repos of the org, and the home gets no notes of it. `--docs <GitHub owner>` keeps them in private
    `<repo>-docs` repos of that account. For a GitHub Enterprise server, give `--host <host>`; with no `--owner`,
    the org has the whole server. Leave `--folder` out when its repos are not in one folder.
  - Do not care: `scrat org skip --owner <owner>`.
  - Each command shows the change only. Show it to the user, then run it again with `--apply`.
- All other repos: `unmatched = "personal"` in `scrat.local.toml`. With no rule, a repo is not traced.
- Later, `/scrat-org-setup <org>` finds what the repos of an org miss: docs, rules for agents, and a map.

Check: in a source repo folder of the user, `scrat tasks list` prints a line that names the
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
`~/.claude/settings.json`, the links of the skills (`scrat-worklog`, `scrat-docs`, `scrat-fix-notes`, `scrat-org-setup`, `scrat-cross-repo`), and the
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
3. Make the project: `scrat tasks setup-project --repo <user>/worklog` shows the plan (the fields Org, Kind,
   Source repo, Date, Done on, Time, Task ID, and the views). With the user's approval, add `--apply`. The project
   opens on its Timeline view, and it shows in the repo. scrat adds a new option of a select field when it needs one.
4. One step in the web UI: open the Timeline view of the project, then Date fields: Date. GitHub sets the date
   field of a Timeline in the web UI only.
5. In `scrat.toml`, add `worklog = true` to `[orgs.personal]`, and the `[worklog]` table that the command printed:

   ```toml
   [worklog]
   repo = "<user>/worklog"
   project = N
   ```

6. If the Markdown calendar has tasks, `scrat tasks migrate` copies them to GitHub. Then run `scrat tasks pull`.

Check: `scrat tasks pull` ends with no error, and `scrat tasks list` works.

### Credentials for agents

`scrat creds run NAME -- CMD` gives the keys of a credential to one command. It needs `sops`, `age`, a private
creds repo and the `[secrets]` table of `scrat.toml`. Read `scrat creds --help` with the user. Never read, print or
write a credential value, and never read or copy the key file.

The layout:

| Where | What |
| --- | --- |
| The creds repo (private, such as `<login>/my-creds`) | `agents-creds.env` (the plain `KEY=value` source) and the workflow |
| The home `<login>/.scrat` | `secrets/agents-creds.enc.env` (written by the workflow) and `secrets/.sops.yaml` (public keys only) |

| Each device | The age key, in the OS credential store: macOS Keychain, Windows Credential Manager or the Secret Service of Linux |

The age key file goes into no repo that the store reaches: not the home, not the creds repo. The user keeps it in a
safe place, such as a password manager. Only a device where the user edits credentials clones the creds repo.

The user does these steps; you can write the files that hold no secret:

1. `[secrets]` in `scrat.toml`: `repo` (the creds repo), `path` (its checkout under `work_root`), `catalog` and
   `protect`. The file names have defaults; write them only to change them: `source`, `workflow`,
   `store` (`secrets`) and `target` (`agents-creds.enc.env`).
2. The home gets `secrets/.sops.yaml` with the age public key of the user (`creation_rules`, `path_regex:
   \.enc\.env$`, `age: age1...`), and `scrat creds workflow check > .github/workflows/check-secrets.yml`.
3. The creds repo gets `scrat creds workflow > .github/workflows/encrypt-agent-creds.yml`.
4. A GitHub App of the user gives the workflow its push token. The user installs it on the home repo only, with the
   repository permission Contents: Read and write. In the creds repo: the variable `PRIV_ACCESS_CLIENT_ID` (the
   client ID of the app) and the secret `PRIV_ACCESS_PRIVATE_KEY` (its private key, the `.pem` file).
5. The user adds a credential with `scrat creds add` in a terminal, or edits `agents-creds.env` by hand, then
   commits and pushes it. The push starts the workflow, which writes `secrets/agents-creds.enc.env` into the home.
6. Each device pulls the home. The user puts the age key into the OS credential store once:
   `scrat creds key-import --file PATH`. Then `scrat creds check --decrypt`. `scrat creds` reads the key from there
   only: when it is missing, empty or wrong, the command stops and asks for `key-remove` and `key-import` again.

Before a creds repo exists, `scrat creds check` and `list` say "no credentials yet" and the next step.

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
   Its step `rules` lists the shell errors that come back: the user accepts or rejects each one (`scrat rules --help`).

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
