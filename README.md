# scrat

Memory and guard rails for coding agents, kept in git.

scrat gives Claude Code a memory in a private git repo that you own. The notes are Markdown files. Each device
pulls them and builds a local search index. Hooks give the agent the right notes at the start of a session. They
also stop the agent before it reads a secret file, or ends a task with no log.

> Status: early (v0.x). Commands can change before v1.0.

## What you get

| You get | How it works |
| --- | --- |
| Memory across sessions and devices | Markdown notes in your private git repo. [Basic Memory](https://github.com/basicmachines-co/basic-memory) indexes them in a local Docker container (PostgreSQL 16 + pgvector). The agent uses the MCP tools `bm_search`, `bm_read` and `bm_write`. `scrat publish` pushes the notes and logs to your private repo |
| The right context, with no prompt | A `SessionStart` hook adds the notes of the current repo: its index note, design notes, due tasks and open decisions. A `PreCompact` hook keeps decisions, note paths and task IDs in the compact summary |
| No lost work | A `Stop` hook blocks the end of a turn when files changed and no task log exists |
| Secrets stay out of the chat | A `PreToolUse` guard denies reads of protected files and SSH commands to the hosts that you list. It is a second net, not a security boundary |
| Keys for one command only | `scrat creds run NAME -- CMD`: a SOPS + age store in git. The keys go only to the environment of `CMD`, and its output shows them as `***`. You approve each run, or one name for the day |
| One setup on each device | One home, `~/.scrat`, like `~/.claude`. The first session of the day pulls it and installs the hooks, skills and `CLAUDE.md` again (symlink, junction or copy). Tested on macOS and Windows |
| Tasks with a history | A worklog on a GitHub Project that opens on a Timeline view (`scrat tasks setup-project` makes it): `scrat tasks log`, `add`, `done`. The agent reads a Markdown copy. `/scrat-worklog` reviews the due work of the org: it checks each due and agent-todo issue, closes the ones that passed and comments on the others (`scrat tasks note`), and does the items that you pick |
| A failed command is a lesson | A hook notes each shell command that fails on a known error, as a shape with no values (`sed -i <str> <path>`), and the command that worked next. `scrat rules review` lists the errors that come back; you approve a rule. Then the agent gets the fix after the error, or the guard refuses the command before it runs |
| Notes that stay true | `scrat freshness` finds notes whose links, code paths or dates no longer match the code and docs. The agent marks each note that it read as ok, stale or wrong; `scrat recall-report` lists the notes to fix first. `scrat notes scan` lists what the notes do not know yet: the proposal rows of the docs boards that no index note names, and the built-in Claude Code memory that is not in the notes (pattern hits by kind, never a value). `scrat notes build --apply` writes the index note of each repo with a docs board, and a Proposals block in it that the next run makes again from the board. `scrat eval` runs your search tests (recall@5, MRR), and `scrat judge` checks the agents' verdicts with a second model, off until `scrat judge setup` turns it on. The skills `/scrat-docs` and `/scrat-fix-notes` keep the docs and the notes in shape, and `/scrat-build-notes` moves the built-in Claude Code memory into the notes, with the owner's decision on each note, an import log (`scrat notes files`, `scrat notes log`) and a pre-commit secret check of the notes repo (`scrat notes check`). After the first import round of a folder, `scrat notes point --apply` (also `scrat install` and the daily sync) sets its `autoMemoryDirectory` to a memory folder in the notes, so new Claude Code memory goes into git and the search. `scrat notes retire-plan` lists the notes that are likely outdated (a retired repo, an old status date, a proposal that is gone, a freshness finding, a stale or wrong verdict, no read in 90 days), and the owner decides each one; `scrat notes retire` moves a note to `archive/`, out of the search, and `scrat notes restore` brings it back |
| Docs of any org, in one place to look | The docs of a repo are its `docs/` folder, or a repo in the account that you choose: `docs = "OWNER"` in `[orgs.NAME]`, or a `[docs]` row `{ path = "...", repo = "OWNER/NAME" }`. `scrat docs get REPO` prints the folder, and clones it with `gh` when it is not on this device. `[accounts]` names another `gh` login for a GitHub owner; your active login does not change |
| A new org in minutes | `scrat org list` shows the GitHub owners on your device; for each one, `scrat org add` or "do not care" (`scrat org skip`). `scrat org scan NAME` lists what its repos miss: docs, a `CLAUDE.md`, a map of the apps. You pick by ID; scrat clones and writes the config, and `/scrat-org-setup` drafts the rest for your approval |
| Many agents, no collisions | The first edit of a session claims its checkout. A second session in the same checkout gets a warning and works in its own git worktree; `scrat claims` lists who works where. `/scrat-cross-repo` leads one change across repos: a plan that you approve, the contract first, one worker for each repo, a review by a new agent, then the release in order. `scrat contracts` finds an old copy of an API file. A repo whose team wants no `CLAUDE.md` can have your private rules in `~/.scrat/agents/repos/` |
| A trace that you can browse | `scrat trace up` starts a self-hosted [Langfuse](https://langfuse.com/) on this machine (Docker). `scrat trace export` sends it the sessions of the recall log: paths, versions and scores, no note text. `scrat quality weekly` runs all the checks once a week |

scrat has no server and no telemetry. Logs keep paths, versions and counts, never prompt text.

## Quick start: let your agent set it up

Open Claude Code in any folder and paste this prompt:

```text
Set up scrat on this machine. Follow https://github.com/phuonghuynh/scrat/blob/main/SETUP.md step by step:
run each step, check its result, and stop with the output when a check fails.
Ask me (with your question tool) before you install a tool, create or clone a repo, or change my Claude Code
settings. My active gh login owns the private repo .scrat: never make it public.
Never show a token, key or password. At the end, run `scrat doctor` and show me the result.
```

## Requirements

macOS, Linux, or Windows with Git Bash. Git, [uv](https://docs.astral.sh/uv/),
[GitHub CLI](https://cli.github.com/), Docker and Claude Code.

## Manual setup

```sh
uv tool install git+https://github.com/phuonghuynh/scrat@v0.17.0
scrat init                        # the home ~/.scrat and your private repo .scrat (asks first)
scrat memory up --client claude   # the local search stack and its MCP server
scrat install --apply             # hooks, SCRAT_HOME, agent files and the recall rule
scrat doctor                      # checks each part
```

scrat is not on PyPI or npm. A package named `scrat` there is a different project. Install only from this repo.

## Benchmarks

Note search: recall@5 0.95. Hook behavior: 39 of 39 checks correct. How we measure, and what we cannot claim:
[benchmarks/README.md](benchmarks/README.md).

## Privacy

- Your notes, logs and config stay in your private repo.
- Your home `~/.scrat` has one private repo, `.scrat`, of your gh login. `scrat init` refuses a public one.
- The judge is off by default. When you turn it on, it sends note text to Anthropic only.
- The trace goes only to a Langfuse on this machine or your LAN, never to a cloud service.

## The name

A squirrel that never lets go of its acorn. Our acorn is code.

## License

Apache-2.0. Report a security problem as `SECURITY.md` tells you.
