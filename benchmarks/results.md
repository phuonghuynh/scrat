# Benchmark results

One row for each run of a benchmark. B1: `scrat bench b1`, note search on the sample corpus (see README.md).

| Date | Bench | Kit | Basic Memory | Model | Machine | Cases | recall@5 | MRR | Search median / p95 | First search | Note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-19 15:17 | B1 | 0.0.1 8607c25+local | 1.1.0 | fastembed bge-small-en-v1.5 | Darwin arm64 | 20 | 0.95 | 0.754 | 35.1 / 51.4 ms | 1043.6 ms | first run: corpus and cases written before the run |
| 2026-12-19 15:21 | B1 | 0.0.1 877a80b | 1.1.0 | fastembed bge-small-en-v1.5 | Darwin arm64 | 20 | 0.95 | 0.754 | 29.1 / 40.3 ms | 1028.0 ms | the commit that adds B1 |
