# Benchmark results

One row for each run of a benchmark: see README.md.

## Note search (scrat bench search)

| Date | Kit | Basic Memory | Model | Machine | Cases | recall@5 | MRR | Search median / p95 | First search | Note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-19 15:17 | 0.0.1 8607c25+local | 1.1.0 | fastembed bge-small-en-v1.5 | Darwin arm64 | 20 | 0.95 | 0.754 | 35.1 / 51.4 ms | 1043.6 ms | first run: corpus and cases written before the run |
| 2026-12-19 15:21 | 0.0.1 877a80b | 1.1.0 | fastembed bge-small-en-v1.5 | Darwin arm64 | 20 | 0.95 | 0.754 | 29.1 / 40.3 ms | 1028.0 ms | the commit that adds the benchmark |

## Hook behavior (scrat bench hooks)

| Date | Kit | Machine | Sessions | Checks | Correct | Missed stops | False stops | Hook median / p95 | Note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-19 15:28 | 0.0.1 d465deb+local | Darwin arm64 | 15 | 39 | 39/39 | 0 | 0 | 79.6 / 147.0 ms | first run: sessions and calls written before the run |
| 2026-12-19 15:35 | 0.0.1 385d289 | Darwin arm64 | 15 | 39 | 39/39 | 0 | 0 | 83.5 / 157.0 ms | the commit that adds the benchmark |
