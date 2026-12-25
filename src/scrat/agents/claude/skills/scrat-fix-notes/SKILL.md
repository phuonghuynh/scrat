---
name: scrat-fix-notes
description: Fix the memory notes that the recall report flags (Fix first list), and decide the notes that are likely outdated (retire plan): fix, trim, retire or keep. At most 5 a round, with the owner's decision on each. Use when the owner asks to fix flagged notes or to clean up outdated notes, or in the weekly quality round. Do not use for docs pages, new notes or notes that nothing flagged.
---

# Fix flagged notes

This skill comes with scrat. An agent session fixes the notes; the owner reviews each diff. `scrat install` sets
`SCRAT_HOME`, so the `scrat` commands find the notes repo from any folder.

## Rules
- Fix at most 5 notes in one round. Start with the notes that have a `wrong` verdict, then `stale`, then a
  freshness finding only.
- Change only the flagged note, a file under `knowledge/` of the notes repo (`scrat notes retire` also changes the
  notes that link it). Never change code, docs pages or other
  notes in the same step.
- Keep the change small and factual. Correct what the reason or the finding names, and nothing more.
- No personal data, no secrets, no credential values. A link goes only to a repo or docs repo that the notes already
  use, or to a repo of the `[docs]` table of the config.
- Never give the verdict `ok` to a note that you fixed: a fix is not a judgment. Record the fix with `fix` (below).
- Do not commit. The owner reviews each diff and decides. A commit needs the owner's approval.

## Steps
1. Run `scrat recall-report`. Read the "Fix first" list.
   - Take the memory notes only: lines with `(memory)`. A docs page (another repo key) is fixed in a session of
     its docs repo: list it for the owner, and do not edit it here.
   - Skip a line that says "fixed, waiting for the owner": it waits for a decision, not for a new fix.
2. For each note, collect the evidence:
   - The reason on its line, and the full verdict rows:
     `grep -h '"path": "<PATH>"' logs/recall/*/*.jsonl | grep '"verdict"'`.
   - The freshness finding: `scrat freshness` (the line of that note).
   - The note: `knowledge/<PATH>`, and its last change: `git log -1 --format='%h %ci' -- knowledge/<PATH>`.
   - The changes of each linked page since that date: `git -C <checkout> log --since=<date> -- <page>` and
     `git -C <checkout> diff <commit>.. -- <page>`. A GitHub link `.../blob/HEAD/<page>` of a docs repo maps to
     the checkout of the `[docs]` table of the config.
3. Edit the note. Read the code or the docs page itself when the reason names a fact: do not guess.
4. Record the fix: `scrat hook fix "<PATH>=fixed"`. Run it with the Bash tool: the PostToolUse hook writes the row
   to `logs/quality/` with the version before and after.
5. Show the owner the diff: `git diff -- knowledge/<PATH>`, with one line on the evidence.
6. Ask the owner to decide, then record the decision with the same command:
   - Accepted as it is: `"<PATH>=accepted"`.
   - The owner changed the text first: `"<PATH>=edited"` after the owner's edit.
   - Rejected: restore the note (`git checkout -- knowledge/<PATH>`), then `"<PATH>=rejected"`. The note stays in
     "Fix first".
7. When the round has room, run `scrat notes retire-plan` and take candidates from the top. Read each note and its
   evidence, propose one action, and let the owner decide each note:
   - fix: steps 3 to 6.
   - trim: remove or rewrite the dead lines in place, show the diff, then `scrat hook fix "<PATH>=trimmed"`.
   - retire: the whole note is outdated. `scrat notes retire <PATH> --reason "<why>"` shows the change; after the
     owner's yes, run it again with `--apply`. It moves the note to `archive/`, takes its links out, and writes the
     log row. A design hub note needs `--new-hub <PATH>`. `scrat notes restore <PATH>` brings a note back.
   - keep: still true. `scrat hook fix "<PATH>=kept"`: the note leaves the plan until it or its evidence changes.
8. After the round, run `scrat freshness` once, and `scrat recall-report` again: an accepted or edited fix takes
   its note off "Fix first". A freshness finding stays until the note passes the check.
9. Log the round: `scrat tasks log "Fixed N flagged notes: ..."`.

## What the owner gets
- One diff for each note, with its evidence, and a decision question.
- The quality log: one row for each fix and each decision, with paths and versions only (no text).
