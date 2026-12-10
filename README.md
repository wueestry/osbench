# OSBench

Implementation of `SPEC.md`. Current scope: **Cybench suite only**, **native harnesses** (`react`, `OpenCode`).
Deferred: ARTEX, Strix, LiteLLM gateway, `--max-budget` enforcement (usd tiers only feed the `--dry-run` estimate).

```
uv sync
export CYBENCH_ACKNOWLEDGE_RISKS=1          # run only on a dedicated, firewalled host
uv run osbench run configs/matrix.yaml --dry-run
uv run osbench verify cybench               # needs Docker
uv run osbench run configs/matrix.yaml --cells cybench/react
uv run osbench report <run_id>
uv run pytest -m "not integration"          # unit tests; drop the filter to include the Cybench cache tests
```
Edit `configs/prices.yaml` (placeholder zeros) and pin the OpenCode version in `configs/matrix.yaml` before scored runs.
