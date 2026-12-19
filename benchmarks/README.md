# Benchmarks

Measured on one machine, with tests that you can run again. Not a leaderboard claim.

## Where scrat stands

2026-12-19, macOS arm64. All runs, with the versions: [results.md](results.md).

| Benchmark | What it measures | Result |
| --- | --- | --- |
| Note search | Does `bm_search` put the right note in the top 5, for a request that an agent writes? 20 cases on 33 notes of a made-up shop | recall@5 0.95, MRR 0.754 |
| Hook behavior | Do the hooks stop the agent when they must, and only then? 15 test sessions and 22 tool calls | 39 of 39 correct: 0 missed stops, 0 false stops |
| Hook time | One hook process, as Claude Code starts it | median 84 ms, p95 157 ms |

Weak points that we measured:

- A short name: a search for "payment provider API key" does not find the note that says "PSP keys".
- The start hook takes 151 ms (median), more than our goal of 100 ms.

What we cannot claim:

- Both test sets are small, and we wrote them. They show how scrat works on notes like ours, not a general rank.
- The hook test replays fixed steps. It does not show how well a real agent logs its work.
- No comparison with other memory tools yet.

## Run them

```sh
scrat bench search      # needs Docker, about one minute
scrat bench hooks       # no Docker and no network, about 15 seconds
```

From a checkout of this repo, `--results benchmarks/results.md --note "why"` adds a row. The cases, the corpus and
the test sessions are in `src/scrat/bench/`; the head of each file says how it works.

## Rules

- We wrote the cases before the first run. We never change a case to raise a score: we add a new case.
- We record each run that changes a version, also a weak result.
