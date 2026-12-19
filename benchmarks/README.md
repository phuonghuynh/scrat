# Benchmarks

Each benchmark measures a part of scrat that other developers can run again on their own machine. The rows of each
run are in [results.md](results.md): the weak results too.

## B1: note search

B1 measures how well `bm_search` finds the right note for a request that an agent writes.

- **Corpus:** 33 notes of a made-up org, `acme`: an online shop with a web shop, an orders API, a billing worker, a
  mobile app and the infrastructure. They are in `src/scrat/bench/corpus/`, in the same form as a notes repo: an
  org hub note, conventions, security, incidents, and a folder for each repo with its index note. Some notes share
  words on purpose (retries, signing keys, logs), so that a search must choose.
- **Cases:** 20 requests in `src/scrat/bench/b1-cases.toml`. Each case has the notes that must be in the top 5
  (`must`) and the notes that are good to find (`good`).
- **Numbers:**
  - recall@5: the part of the must notes in the top 5, the mean of all cases.
  - MRR: the mean of 1 / rank of the first must note in the top 10. A case with no must note in the top 10 gives 0.
  - Search median and p95: the time of one `bm_search` in a warm server.
  - First search: the first search of a server, which loads the embedding model.

### How it runs

1. It copies the corpus into a new temp folder.
2. It starts the search stack of scrat (Basic Memory and PostgreSQL with pgvector) for that folder, as its own
   Docker Compose project `scrat-bench`. Another stack on the machine, such as the one of your notes, does not
   change.
3. It indexes the notes, then starts one MCP server, as an agent session does. One search loads the model. Then it
   sends one `bm_search` for each case, with the arguments of an agent: project `main`, the default search mode,
   10 results.
4. It stops the stack, and deletes its volumes and the temp folder.

### Run it

You need Docker. The first run downloads the images and the embedding model. A run takes about one minute.

```sh
scrat bench b1                    # the report only
scrat bench b1 --dry-run          # checks the cases and the corpus, with no Docker
```

To add a row to [results.md](results.md), run it from a checkout of this repo:

```sh
uv run scrat bench b1 --results benchmarks/results.md --note "why you ran it"
```

### Rules

- The corpus and the cases were written before the first run. Do not change a case or a note to raise a score.
  Add a new case, and give the old one a `retired` date. A real error in a case, such as a wrong path, is the one
  fix.
- Record each run that changes a version: Basic Memory, the embedding model, the runner or the corpus. Record a weak
  result too.
- Compare the search times on one machine only. The machine is in each row.

### What B1 does not measure

- Which notes the start hook gives, and how the agent uses a result.
- A large notes repo: the corpus has 33 notes.
- Requests in other languages than English.

### The first result

2026-12-19: recall@5 0.95, MRR 0.754. The two runs of that day gave the same ranks.

- The one miss: the case `psp-key-rotation` asks about the "payment provider API key"; the note says "PSP keys".
  The search does not link the short name to the long one.
- The hub note `acme/architecture.md` is often first: it names each service. In 7 cases the must note is second,
  third or fourth.

## Later

- B2, hook behavior: fixed test sessions for the finish check, the guard and the failure rules.
- B3, chat memory: LongMemEval with one answerer and one judge model. Optional. Its data is downloaded at run time
  and never goes into git.
