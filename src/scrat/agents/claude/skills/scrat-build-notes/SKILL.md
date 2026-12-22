---
name: scrat-build-notes
description: Move the facts of the built-in Claude Code memory (~/.claude/projects/*/memory) of one repo into the notes of Basic Memory, one round at a time, with the owner's decision on each note, and record each source file in the import log. Use when the owner types /scrat-build-notes, asks to import or move the agent memory into the notes, or picks the item at /scrat-worklog. Do not use to fix flagged notes (scrat-fix-notes) or to write docs.
argument-hint: "[repo]"
---

# Build the notes from the built-in memory

This skill comes with scrat. An agent moves the facts of the built-in memory into the notes; the owner decides each
note. `scrat install` sets `SCRAT_HOME`, so the `scrat` commands find the notes repo from any folder.

## Rules
- One round is one repo, or 10 notes or less. The owner decides each note before it is written.
- A note holds no secret value, no credential, and no patient data. A value that agents need goes to the
  credentials store: the owner adds it with `scrat creds add`; the note keeps only its catalog name.
- Name each line that looks like a person's name, a phone number, an email address or a record ID, and ask the
  owner. When you are not sure, leave the line out.
- The memory of an org with `notes = false`, or of a folder that `[notes] skip` names, stays on the device.
  `scrat notes files` refuses it: do not read it.
- Never delete or change a built-in memory file. Never run `git commit --no-verify`: the pre-commit check stops a
  commit with a pattern hit, and only the owner may go around it.
- Facts go to the notes of the repo that they are about, which is not always the repo of the folder.
- The docs win. A fact that a docs page states already gets a link to that page, not a copy. A design change goes
  to the docs (the scrat-docs skill), not to a note.
- Do not commit. `scrat publish` needs the owner's approval.

## Steps
1. Run `scrat notes scan`. Take the repo that the owner names (the argument), else ask the owner: offer the repos
   with new or changed files, the smallest first.
2. Run `scrat notes files <repo>`. It lists each new or changed file: source ID, type, pattern hits and path.
3. Read each file, then sort it:
   - A: a fact about a repo: a command, a path, a check, a host role, a way that worked.
   - R: a work rule for the agents (most files of the type `feedback`).
   - D: finished, out of date, or wrong: the current code, docs or worklog say otherwise. Check it; do not guess.
   - S: it holds a secret value (the "Hits" column, or a value that you see).
4. Plan the target of each file:
   - A: a note under `repos/HOST/OWNER/REPO/` of that repo, one note for each subject (such as
     `repos/github.com/acme/app/deploy.md`). Add to an existing note when its subject fits.
   - R: a line in the note `repos/HOST/OWNER/REPO/agent-rules.md` of the repo, or, for a rule of all repos, a
     proposed line for the kit `CLAUDE.md`. A proposed `CLAUDE.md` line is a change in another repo: offer it, and
     do not make it here.
   - D: no target.
   - S: the note keeps the catalog name only. When the value is not in the credentials store yet, the item waits.
   - A new note gets one link line in the repo index note, outside the Proposals block:
     ``- Basic Memory: `bm_read` in `main`: `PATH` (what it holds)``.
5. Write each new or changed note as a diff, not on disk yet. A note: a title, one line `Source: built-in memory,
   imported YYYY-MM-DD`, short facts, links to the docs pages. 60 lines or less.
6. Show the owner a table: number, source file, class (A, R, D, S), target, one line on the fact. Then each diff.
   Ask once with AskUserQuestion:
   - "Write all as shown";
   - "Decide by number" (the owner types the numbers to write, to change, and to drop);
   - "Not now".
7. Write the decided notes with `bm_write` or `bm_edit`, in project `main`. Then the index note links.
8. Log each source file of the round:
   - written: `scrat notes log <SOURCE>... --action write --target <knowledge-relative note>`;
   - a proposed rule: `scrat notes log <SOURCE> --action rule --target <the CLAUDE.md path>`;
   - moved to a place outside the notes that the owner chose: `scrat notes log <SOURCE> --action move --target
     <the place>`;
   - dropped by the owner or class D: `scrat notes log <SOURCE>... --action drop`.
   A write refuses a target note with a pattern hit: remove the value, then log again.
9. Run `scrat notes files <repo>` again: it shows "Nothing new" when each file is logged.
10. Log the round: `scrat tasks log "Imported N memory files of <repo>: ..."`. Offer `scrat publish` to the owner.

## What the owner gets
- One table and one diff for each note, and one question for the round.
- The import log `logs/notes/DEVICE/YYYY-MM.jsonl`: the source, its blob hash, the action and the target. No note
  text. The next `scrat notes scan` lists only new or changed files.
