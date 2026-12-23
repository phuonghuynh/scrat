---
name: scrat-docs
description: Maintain documentation and proposals with the docs framework (Diátaxis + proposals board + decision log). Use for documentation edits, proposals, task completion, or approved weekly docs reviews. Do not use for unrelated research.
---

# Documentation Lifecycle

This skill comes with scrat. `scrat install` sets `SCRAT_HOME`, so the `scrat` commands find the notes repo from any
folder.

## Layout of each docs repo
- Use the documentation directory in repository instructions; otherwise the root `docs/` folder (often its own git repo).
- Only these parts sit at the docs root:
  - `index.md` or `README.md`: the start page, with an "Agents: read first" block and a "How these docs work" block.
  - `tutorials/`, `how-to/`, `reference/`, `explanation/`: the [Diátaxis](https://diataxis.fr/) types.
  - `explanation/decisions.md`: the decision log, one row per finished proposal (date, decision, outcome, path).
  - `proposals/index.md`: the board, with these sections:
    - Live, with open checks: `| Proposal | Live since | Review on | Open |`.
    - Designs, not built: only designs for the next 3 months. Columns: `| Proposal | Status | Build on | Open |`
      ("Build on" is added to a board at its first build date decision).
    - On hold: one line that links the repo's GitHub issues with the label `on-hold`.
    - Open checks from finished work.
  - `proposals/yyyymmddhhmm-name/`: one open proposal: `proposal.md`, `diagrams/*.md` (Mermaid), `mockup/`.
- Area folders inside the Diátaxis types (see "Decision records"). Make a folder when its first page is needed:
  - `reference/architecture/index.md` (parts, boundaries, data flow, deploy) and `reference/architecture/topology.md`
    (the one living topology diagram, Mermaid).
  - `reference/ui/index.md`: the UI rules that two or more apps or features share. App UI pages stay in `reference/apps/`.
  - `explanation/<area>/index.md` and `explanation/<area>/NNNN-short-name.md`: the decision records of an area.
  - `explanation/<feature>-decisions.md` stays: decisions for one feature only.
- A recipe is a how-to. A test record or a one-time report goes into a reference page or a decision row, then it is deleted.
- Ask for the location only when no directory is configured or discoverable.

## Write a proposal
- One status line with one date. Deploy facts are one line: `Shipped: PR #N, YYYY-MM-DD`.
- Include a topology diagram (components, connections, data flow). Use Mermaid in `diagrams/*.md`.
- For UI proposals, add a mockup (layout, navigation, key states) and a UI topology diagram.
- Add one row to the board in the same edit.

## Complete a task
1. Update the proposal status line and its board row. At LIVE, set "Review on" = live date + 7 days. When the org
   uses the GitHub worklog, then run `scrat tasks reviews --apply`: the worklog gets its "Board review" task (the
   board wins). To postpone a review, change the "Review on" cell, then apply.
2. Update reference and how-to pages with the built behavior: key classes, functions, routes, architecture, UI.
3. Do not delete the proposal at task completion: it stays until its approved review.
4. Keep retained files outside `.ignoreme/`: it holds temporary files only.
5. A feature is done when it works on one device. A step that each device runs (pull, install hooks or agent
   files) is not an open check: add it to the device check of the start hook, or to the setup in the README.
6. The board's "Review on" column is the review queue. Do not keep a second queue in memory.

## Review completed work
- In a later session, read the boards when relevant and offer, in one line, the reviews whose "Review on" date has passed.
- Ask for approval before each review. Never start a clean-up without approval. One exception: when the owner
  closed the "Board review" task of a proposal in the worklog (on GitHub) and the proposal is still Live, the close
  is the approval. `scrat tasks reviews` and the start hook name these as "docs"; the worklog issue has the label
  `docs-review-due`. Read the comments of the issue (`scrat tasks reviews` shows them): the owner's comment says the
  action, such as review and delete or trim, postpone (a new "Review on" date), put on hold, or drop. With no
  comment, do the review steps below. The label leaves by itself when the board changes.
- Second exception: in a review of the due work of the org (`scrat tasks daily`), an owner comment on a closed
  worklog issue, or the owner's pick of an item, approves the change of the related proposal: update it, trim it to
  its open part, or delete it when no open work is left. Do the steps below. After the change,
  `scrat tasks todos --done N "what was done"` marks the comments as handled.
- After approval:
  - Put the "what" in reference and how-to pages. Put the "why" (rejected options, owner decisions) in an
    explanation page, plus one row in `explanation/decisions.md`.
  - Sort each owner decision of the proposal by its scope:
    - One feature only: the feature page `explanation/<feature>-decisions.md`.
    - Two or more apps or features, or a pattern for later work: one record in `explanation/<area>/`.
    - A big proposal changes the topology, adds an app, a service, a queue or a group of tables, or sets a shared
      pattern. Each of its decisions gets a record, or supersedes an old record.
  - Merge the proposal's `diagrams/topology.md` into `reference/architecture/topology.md`. There is one current
    diagram, not one for each proposal.
  - Merge the shared parts of a UI mockup into `reference/ui/`, and the app parts into `reference/apps/`.
  - When a new record replaces an old one, set the old one to `Superseded by NNNN, YYYY-MM-DD`. Update the reference pages.
  - The row in `decisions.md` names the new records in its Outcome cell, for example "Records: technical/0007".
    Old rows stay as they are.
  - A design that is not built gets no record. It stays on the board, or goes on hold.
  - Move each small open check to "Open checks from finished work" on the board.
  - After the board edit, run `scrat tasks reviews --apply`: it closes the review task.
  - Delete the proposal (git history keeps it). Trim a proposal that still has open work to its open part.
- Reference pages hold no PR numbers, run IDs or deploy times. Split a page above 500 lines at its next edit.
- Preserve unfinished items, unrelated files and other sessions' uncommitted edits (`git status --short -- <path>` first).
- Commits and pushes need the owner's one-time approval (or an approval for that day's session). Pull the latest first.

## Decision records
- A decision record is one short file for one decision that affects two or more apps or features, or sets a
  pattern for later work. The form follows MADR (Markdown Architectural Decision Records): use
  [record-template.md](record-template.md).
- Areas: `architecture` (parts, boundaries, data flow, deploy topology), `technical` (libraries, frameworks,
  conventions, test gates), `ui` (screen patterns that two or more apps share), `security` (sign-in, roles,
  encryption, personal data, secrets). A repo uses only the areas that it needs. A decision that fits two areas
  goes into the area of its main effect; the index of the other area links to it.
- File: `explanation/<area>/NNNN-short-name.md`. One number sequence for each repo, across all its areas.
- 60 lines or less. Status line: `Status: Accepted YYYY-MM-DD.`, `Status: Superseded by NNNN, YYYY-MM-DD.` or
  `Status: Retired YYYY-MM-DD.` Then `Area:` and `Source:` (the proposal folder and decision ID, or the old page).
- Never delete a record. A superseded record stays, so agents see the history. Reference pages show only the current state.
- No PR numbers, run IDs or deploy times. Name the proposal folder, so that `git log` finds the full text.
- `explanation/<area>/index.md` lists each record of the folder in a table: number, linked title, status. Agents read
  this list first. `scrat check-links` checks the Status line of each record and that the index lists each record.
- Decisions that cover two or more repos of an org: one shared docs repo of the org, folder
  `explanation/architecture/`. A repo record that depends on one links to it with a GitHub link. The hub note of the
  org (`hub` of the org in `scrat.toml`) links to these records.
- Existing pages: no mass move. A repo gets records at its next review or page edit.

## Decide the build date of an old design
- A design needs a decision when all these are true: today is the 14th of the month or later; the design is 3 months
  old or more (calendar months from its folder date); its "Build on" cell has no date from today to 3 months from
  today.
- From the 14th to the month end, the monthly design review of `/scrat-worklog` (`scrat tasks daily`) shows these
  designs of every docs repo of the org in one table. The start hook gives only the counts, in the daily ask.
- For each design, the owner chooses one of these:
  1. Build on: write the build date (`YYYY-MM-DD`) in "Build on". A new date replaces the old one.
  2. Hold: follow "Put a design on hold".
  3. Ignore: change nothing. The design stays in the table until the month end, and again from the next 14th.
- Write a build date in one edit: the "Build on" cell, and a short note in the Status cell, such as
  "Build on set by the owner, 2026-12-15". If the board has no "Build on" column, add it to each row of the
  Designs table first. Pull the docs repo before the edit. Commits and pushes need the owner's approval.
- The board is the one queue for build dates. Do not add a worklog task for a build date.

## Put a design on hold
Boards keep only live work and designs for the next 3 months. A design goes on hold only when the owner says so: in
the monthly design review, or on any other day.
1. Pull the docs repo. The files of the proposal must be on GitHub with no other change, so that git can give them
   back.
2. Run `scrat tasks --org ORG daily --hold REPO/PROPOSAL ...` (PROPOSAL is the folder name). It prints a plan. Then run
   it again with `--apply`. It makes one GitHub issue in the docs repo with the label `on-hold`: the hold date, the
   board status and open items, the goal, the git ref of the files and the restore command. Then it deletes the
   proposal and its board row.
3. Point each line that the command lists at the issue: relative links, GitHub links from other docs repos, and
   plain-text paths in backticks. Run `scrat check-links`.
4. Ask the owner for the commit of the docs repo.
- An org with no GitHub worklog has no `--hold`: do the same steps by hand. The issue body starts with
  `**On hold since YYYY-MM-DD.**`.
- The board's "On hold" section has one line with the link `https://github.com/<owner>/<docs-repo>/issues?q=label%3Aon-hold`.
- A hold lasts 3 months. After that, the monthly design review asks the owner about each expired design:
  - Extend: `daily --extend REPO#N`. The date starts again, 3 months from today.
  - Remove: `daily --remove REPO#N`. The issue closes and the label leaves. The design has no hold date any more, and
    git keeps its files.
  With no answer, the design stays on hold and shows again. Never remove a design without the owner's answer.
- To start the work again, run the restore command of the issue, add a board row, then use `daily --remove`.
- Yearly check: in January, the monthly design review gives one line with the count of all on-hold designs. Ask the
  owner before you list them.

## Check
- Docs are read as Markdown files, by agents and by the owner. There is no docs site: never start or build one to verify.
- Links are relative `.md` links (no `/reference/x` site-root links). Before a commit, run
  `scrat check-links [docs dir ...]` (no argument: every repo of the `[docs]` table in `scrat.toml` and
  `scrat.local.toml`).
- Diagrams: one fenced `mermaid` block per `diagrams/*.md` file; no `;` or `#` in sequence messages.
