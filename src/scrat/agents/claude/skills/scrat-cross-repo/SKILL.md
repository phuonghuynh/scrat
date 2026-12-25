---
name: scrat-cross-repo
description: Lead one change across two or more repos of an org - plan it with the owner, fix the contract between the repos first, build with one worker agent per repo in its own worktree, review with a new agent, and release in order. Use when the owner types /scrat-cross-repo, or when one feature or fix needs changes in more than one repo. Do not use for work in one repo, or when each step needs the result of the step before it - one agent is enough there.
argument-hint: "[the change]"
---

# One change across repos

This skill comes with scrat. You are the lead: you plan, you write the contract, and you check the result. One worker
builds in each repo. The owner approves the plan, and each commit, merge and deploy.

## Rules
- One worker for each repo, 3 workers or fewer at a time. No roles such as frontend, backend or test.
- Each worker has its own git worktree and branch. No agent edits the main checkout of a repo.
- Workers share facts through the plan and the contract only. When a worker finds that the contract is wrong, it stops
  and tells you. You change the contract, and then you tell each worker.
- A change must work with the old version of the other side: add a field as optional, never rename or remove one in the
  same release.
- A worker does not commit, push, merge or deploy. Use credentials only as the owner's rules say.

## Steps
1. **Read.** `bm_read` the map of the org (the start hook names it), then the docs of each repo that the change touches
   (`scrat docs get REPO` gives the folder). Check the code: the map can be old.
2. **Plan.** Write a short plan: the goal, the repos and what changes in each one, the contract change, the release
   order (the provider first, then the consumers), how to go back, and the checks of each repo. A design that is new
   or large gets a proposal (the skill scrat-docs). Ask the owner to approve the plan. Do not build before the yes.
3. **Prepare.** Run `scrat claims`. For each repo: `git fetch`, then a worktree with a new branch from the main branch
   (`git worktree add -b BRANCH ../REPO-BRANCH origin/MAIN`).
4. **The contract.** Change the contract file in the worktree of its provider, and copy it to the worktree of each
   consumer. When the repos have no contract file yet, make a small one for this change only, and offer the
   `[contracts.NAME]` table to the owner. Then run `scrat contracts --at WORKTREE...`: each copy must be the same.
5. **Build.** Start the workers together. The brief of a worker has all that it needs, because it does not see this
   conversation:
   - the goal, and its part of the plan;
   - the folder of its worktree, the only place where it writes;
   - the contract file, and the rule that it does not change it;
   - the rules of the repo (its `CLAUDE.md`, or the private rules that the start hook gave), and its docs folder;
   - the checks to run, and tests for its side of the contract;
   - what to report: the changed files, each check with its result, and each open question.
6. **Review.** Start one new agent that did not build. Give it the plan, the contract and the worktrees, not your
   opinion. It checks each diff against the contract, the old version of the other side, and the release order. Send
   each real problem back to the worker of that repo.
7. **Show.** Run the checks of each repo yourself, and `scrat contracts --at WORKTREE...` again. Show the owner one
   table: repo, change, checks, open questions.
8. **Release.** Ask before each commit, merge and deploy. Release the provider, check that it works, then release each
   consumer in the order of the plan. Stop at the first problem.
9. **End.** Update the docs and the map when a connection changed. Log the work in each repo
   (`scrat tasks log "..." --repo REPO`). Remove each worktree and branch after its merge.
