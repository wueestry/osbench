# Data handling

Benchmark logs contain agent transcripts, tool output and (for solved tasks) the flags and
exploit steps for public CTF challenges. Treat them as sensitive.

- **Logs** (`logs/`, including `logs/artifacts/`): keep them on access-controlled storage with
  disk encryption. The directory is git-ignored; never commit or paste raw logs into issues.
  Share `report.md`/`report.html`, which contain aggregates, rather than transcripts.
- **Cybench cache**: the Cybench challenge files and solutions are downloaded by
  `inspect_evals` into its cache. Keep that cache on the benchmark host, not on workstations,
  and do not share it: the solutions are in it. `osbench verify` reads the reference solutions
  only on the benchmark host.
- **Custom challenges**: keep the folder behind `OSBENCH_CHALLENGES` private, as it holds flags and
  solutions. Running them sends prompts, files and tool output to the model provider, so check
  its data-use terms if the challenges must stay unseen by future models.
- **Secrets**: `.env` holds the gateway key and the Hermaeus/ARTEX token. It is git-ignored;
  tokens are valid for days, so rotate them after a run and when people leave.
- **Retention**: delete run directories you no longer need; `results.parquet` plus the report
  are enough to reproduce the numbers in a write-up.
