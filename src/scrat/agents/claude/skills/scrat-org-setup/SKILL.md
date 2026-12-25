---
name: scrat-org-setup
description: Set up an org in scrat - ask the owner which orgs to manage and where their docs live, scan the repos, do the picked suggestions, and draft the missing CLAUDE.md files, docs start pages and the map of the apps, each with proof and the owner's approval. Use when the owner types /scrat-org-setup, wants to add a new org or company to scrat, or asks what the repos of an org miss. Do not use for one task in one repo, or to edit existing docs (scrat-docs).
argument-hint: "[org]"
---

# Set up an org

This skill comes with scrat. `scrat org` finds facts and writes config rows. An agent writes the drafts; the owner
decides each one. `scrat install` sets `SCRAT_HOME`, so the `scrat` commands work from any folder.

## Rules
- Ask before each write: a config row, a clone, a file, a new GitHub repo. A commit or push needs its own approval.
- Write only to the docs home of the repo. Never copy docs or facts of an org with `docs = "repo"` to a personal repo
  or to the notes.
- A command goes into a draft only when a file of the repo proves it, and you ran it or say that you did not.
  Do not run a command that deploys, publishes, deletes, or changes data.
- Do not open key files, `.env` files or credentials. A repo that holds keys gets no draft: tell the owner.
- A `CLAUDE.md` never links to a docs repo that the team cannot open. The start hook of scrat gives that path.
- Do not add AI credits or generated-by lines.

## Steps
1. **The org.** With no org in the argument, run `scrat org list`. For each owner with "no answer", ask once with
   AskUserQuestion: manage it, do not care, or not now.
   - Do not care: `scrat org skip --owner OWNER`, show it, then `--apply`.
   - Manage it: ask where its docs live: in the repos of the org (the default), or in private repos of an account
     that the owner names. Then `scrat org add NAME --owner OWNER --folder FOLDER [--docs ACCOUNT] [--login LOGIN]`,
     show it, then `--apply`. For a GitHub Enterprise server add `--host HOST`; with no `--owner`, the org has the
     whole server. Leave `--folder` out when the repos are not in one folder.
   - A new account: the owner makes it and runs `gh auth login`. Then pass `--login`.
2. **The scan.** Run `scrat org scan NAME --remote`. Show the owner a short summary and the first table of
   suggestions. Ask which IDs to do, then run `scrat org scan NAME --remote --apply ID...` with these IDs only.
3. **The drafts.** Ask which repos to do first. Offer the active repos with the newest commits, 3 or fewer in one
   round. For each repo, pull the latest state, then work in a git worktree on a new branch:
   - `rules`: a `CLAUDE.md` of 60 lines or less: what the repo is, setup, test, lint and build commands, files that an
     agent must not edit and why, and which repos use its API. Leave out what the code shows by itself.
   - `docs-new`: `docs/index.md` with an "Agents: read first" block. Follow the skill scrat-docs. For a docs home in
     an account, ask first, then `gh repo create OWNER/REPO-docs --private`.
   - `map`: one page for the org: a table of the apps (runs on, docs), then one line for each connection. Take each
     connection from the code or the docs, with a link to the proof. With `docs = "repo"`, it goes to the repo that
     the owner names. Else it is a note, and `hub` in `[orgs.NAME]` names it.
4. **The approval.** Show each draft with its proofs: the file for each command, and the result of the run. Mark each
   line that you are not sure of. The owner accepts, changes or drops each draft.
5. **The end.** After the approval, commit on the branch and open the pull request that the owner asked for. Run
   `scrat org scan NAME` again and show what is left. Log the work: `scrat tasks log "..."`.

## A private rules file
When the team does not want a `CLAUDE.md`, write the rules to `agents/repos/HOST/OWNER/REPO.md` in the scrat home
(lower case, such as `agents/repos/github.com/acme/app.md`). The start hook gives the first 4,000 characters to each
session of that repo. Do not copy these rules into the repo.
