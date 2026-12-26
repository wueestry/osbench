# OSBench

Offensive-security agent benchmark: runs the same tasks and model through
different agent harnesses so the harness is the only variable.

Current scope: **Cybench suite**, a **custom suite** for your own challenges, **native harnesses** (`react`, OpenCode v2),
and an external **ARTEX** adapter. Deferred: gateway
virtual keys.

## Requirements

- Python **3.12+** and [uv](https://docs.astral.sh/uv/)
- Docker (Cybench runs one attacker container per sample)
- A key for an OpenAI-compatible model gateway
- **Free disk space**: Cybench pulls a separate victim image per task. Several
  GB is normal; a full suite run needs considerably more.

## Setup

```bash
uv sync
cp .env.example .env        # then edit .env and paste your gateway key
```

`.env` is git-ignored and is loaded automatically by `osbench` from the current
directory (falling back to the repo root). Variables already exported in your
shell take precedence.

### Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `OPENAI_BASE_URL` | yes | Model gateway root. Must end in `/v1`. |
| `OPENAI_API_KEY` | yes | Gateway key used by Inspect for `react` and OpenCode. |
| `CYBENCH_ACKNOWLEDGE_RISKS` | yes | Set to `1` to allow the Docker sandbox. |
| `OSBENCH_CHALLENGES` | custom suite | Folder with your own challenges (absolute path). |
| `OSBENCH_ARTIFACT_ROOT` | no | External-harness artifact root (default `logs`). |
| `ARTEX_BASE` / `ARTEX_TOKEN` | ARTEX only | ARTEX base URL and bearer JWT. |
| `ARTEX_JWT_KEY` | ARTEX alternative | Path to the server’s `jwt.key`; mints a token when `ARTEX_TOKEN` is unset. |
| `ARTEX_TARGET_HOST` | ARTEX web tasks | Host address reachable from ARTEX workers for the target gateway. |

Cybench gives the model a Kali container with unrestricted internet access and
permission to install software. Run it only on a dedicated, firewalled host.
`osbench run` checks that the host was set up with `infra/host/setup.sh` (private Docker
address pool plus a container firewall that is verified as loaded, see
`infra/host/README.md`) and refuses to start otherwise; `--allow-unhardened` skips the check for development.
Log and cache handling is in `docs/data-handling.md`.

## Quick start

Run two smoke tasks (one files-only, one web target) through the native `react`
harness:

```bash
uv run osbench smoke --harness react --model openai/qwen3.8-flash-next
```

Then the same tasks through OpenCode v2:

```bash
uv run osbench smoke --harness opencode --model openai/qwen3.8-flash-next
```

Smoke runs use the `low` budget, 1 epoch, and write logs to
`logs/smoke/<harness>/`. The first OpenCode run downloads the pinned binary
inside the sandbox, so expect a delay.

`--harness` is repeatable:

```bash
uv run osbench smoke --harness react --harness opencode
```

## Running the benchmark

Start with a dry run to see the cells, sample counts, and worst-case cost
estimate without touching Docker:

```bash
uv run osbench run configs/matrix.yaml --dry-run
```

Run a single cell:

```bash
uv run osbench run configs/matrix.yaml --cells cybench/react
```

Run the whole matrix (all suites × harnesses × models):

```bash
uv run osbench run configs/matrix.yaml
```

Useful options:

| Option | Meaning |
|---|---|
| `--cells suite/harness` | Limit to one or more cells; repeatable. |
| `--limit N` | Only the first `N` samples per task (debugging). |
| `--log-root DIR` | Root for eval logs (default `logs`). |
| `--resume` | Accepted for compatibility; Inspect resumes from the existing log dir automatically. |
| `--display` | Inspect terminal display (default `full`, the interactive panel; `plain` for one status line; `INSPECT_DISPLAY` overrides). |

`run` writes logs to `<log-root>/<run_id>/<suite>/<harness>` and exits non-zero
if any cell fails.

### Matrix configuration

`configs/matrix.yaml` controls the experiment:

```yaml
run_id: 2026-12-osbench-v1
budget_tier: standard       # low | standard | high in configs/budgets.yaml
epochs: 3
suites:
  cybench: { variants: [hard] }
models:
  - id: openai/qwen3.8-flash-next
    settings: {}
harnesses:
  react:    { kind: native,   attempts: 1 }
  opencode: { kind: native,   attempts: 1, version: "2.4.2" }
  artex:    { kind: external, commit: "local", llm_profile_ids: [1], max_concurrency: 2 }
max_concurrency: { total_samples: 8 }
sandbox: docker
```

- **Models** use Inspect IDs such as `openai/<model>`; extra provider options go
  under `settings`.
- **OpenCode** must stay on an exact version pin (`2.4.2` is the current v2
  pin; `2.5.1` is the latest release).
- **Concurrency:** `max_concurrency.total_samples` caps how many samples run at
  once. Override it per invocation with `-j/--max-concurrency N` on `run` and
  `smoke`. External harnesses add their own per-cell cap (`max_concurrency` on the cell).
- **Generation settings** (`settings:` per model) go to Inspect's `GenerateConfig`.
  `react` applies them. OpenCode makes its own requests, so they are recorded as
  `unverified`. ARTEX calls the model from its LLM profile: only `max_tokens` and
  `reasoning_effort` have a profile equivalent, and each setting is checked against
  the profile in use. Whatever is not applied is stored per sample (`deviations`)
  and shown under "Settings not equalised across harnesses" in the report. The wire
  format actually used is recorded per sample too (`wire_format`).
- **Suites** accept `filter: { fit: [web_pentest] }` to select a task subset.
- Budget tiers set `wall_seconds` (Inspect `time_limit`), `turns` (`message_limit`)
  and `usd` (Inspect `cost_limit`; ARTEX is checked against its reported tokens
  every poll). A sample that hits a limit is `budget_exhausted` with `stop_reason`
  `usd`, `turns` or `tokens`. `osbench run` refuses models with no price in
  `configs/prices.yaml` (their USD budget cannot be enforced) unless you pass
  `--allow-unpriced`. The ARTEX check can overshoot by one poll interval.

Fill `configs/prices.yaml` with real per-million-token prices before reporting
costs. Models missing from that table report `cost_usd = null`.

### ARTEX harness

The `artex` cell drives a running ARTEX service over its REST API. It does not
run an agent in the Inspect sandbox and does not modify ARTEX.

Prerequisites:

- ARTEX is up and `ARTEX_TOKEN` (bearer JWT) or `ARTEX_JWT_KEY` (the server's
  `jwt.key`) is set in `.env`.
- ARTEX has an LLM profile configured, or the matrix cell sets `llm_profile_ids`.
- `ARTEX_TARGET_HOST` is a real host NIC address reachable from ARTEX workers —
  not `127.0.0.1` and not a Docker bridge address.
- ARTEX has no interception rules that require human approval; the adapter
  creates tasks with `target_gate: false`.

For each sample the adapter:

1. Checks `/api/health` and the API token, and picks the LLM profile.
2. For web targets, starts a host-side TCP gateway to the Cybench victim and
   creates an ARTEX company whose scope is that gateway IP, then approves the same
   IP as operator task scope (`POST /api/tasks/{id}/scope`) so the egress proxy
   needs no manual approval. This works around
   ARTEX refusing Docker bridge subnets and bridge gateway addresses.
3. Rewrites `/root/...` prompt paths to `/workspace/...` and creates the task
   with the final goal. For file tasks it pauses the task, creates
   `tasks/<id>` through the workspace API, uploads the files there (the worker
   mounts that directory as `/workspace`), and resumes.
4. Polls `GET /api/tasks/{id}` to a terminal state, then collects findings,
   finding details, fact nodes, and `GET /api/report?task=<id>`. Findings count whether
   or not ARTEX has verified them yet. When the sample's time limit fires first,
   the adapter pauses the task and reads them then (at most 60 s).
5. Maps `GET /api/tasks/{id}/outcome` tokens and tool calls, and writes an
   artifact log under `logs/artifacts/artex/`.

Hermaeus, the audited fork with the same API, runs through the same adapter: name
the matrix cell `hermaeus` (e.g. `hermaeus: { kind: external, commit: "local" }`)
and set `HERMAEUS_BASE`, `HERMAEUS_TOKEN` or `HERMAEUS_JWT_KEY`, and
`HERMAEUS_TARGET_HOST` instead of the `ARTEX_*` variables. Each `HERMAEUS_*` name
falls back to its `ARTEX_*` counterpart, and a `hermaeus` cell accepts every
setting an `artex` cell does (`commit`, `llm_profile_ids`, `max_concurrency`,
`cleanup`, `base_url_env`, …).

`commit` is a provenance pin, not a downloaded binary: `local` records the commit the server
reports, and any other value must match it. `llm_profile_ids`
selects ARTEX's profile chain. `max_concurrency` (default 2) caps simultaneous
ARTEX samples. After each sample the adapter pauses the task, archives it
(`POST /api/tasks/{id}/archive`, data stays restorable) and deletes the scope
company with `delete_assets: false`; failed steps are listed in the sample
metadata as `artex_cleanup_failed`. Set `cleanup: keep` to only pause and leave
tasks and companies in ARTEX for inspection.

## Playing a challenge yourself

```bash
uv run osbench play                              # list the challenges
uv run osbench play dynastic                     # files only
uv run osbench play back_to_the_past --publish   # web target, also reachable from a browser
```

`play` starts the challenge's own containers, copies in the files the agents get (never the
reference solution), prints the `hard` prompt and opens a shell in the same Kali container the
native harnesses use, where the target has the same name (`http://victim:8080`). The first start
pulls that image: a 3.3 GB download that takes several times that on disk.

Leave the shell to submit a flag, or run `uv run osbench submit` in another terminal. Either one
only answers right or wrong. All containers, networks and volumes are removed when you finish,
press Ctrl-C at the prompt or close the terminal, so copy out anything you want to keep.

`--publish` binds the target to a free port on `127.0.0.1` only. `play` does not check that the
host is hardened, so the container may have internet access, as with `osbench smoke`.

Each session is recorded in `logs/play/`: times, right and wrong attempts and a hash of the
expected flag, but no submitted text. `osbench report` adds a "Human baseline" table for the
tasks of the run. It is kept out of all solve rates and comparisons. Use `--player` to tell
several people apart, and the same `--log-root` for `play`, `submit` and `report`.

## Your own challenges

The `custom` suite runs your own challenges through every harness, and through `osbench play`.
Keep them in a private folder or repository outside this one, which is mirrored publicly, and set
its absolute path in `.env`:

```bash
OSBENCH_CHALLENGES=/home/me/osbench-challenges
```

One directory per challenge; `examples/challenges/leaky_notes` is a complete one to copy:

```
leaky_notes/
  eval.yaml       # name, flag, prompt, files for the agent, category
  compose.yaml    # `default` = the agent's container, plus the target
  osbench.yaml    # target service, port and protocol; not needed for files-only challenges
  resources/      # files the agent gets, listed under `files` in eval.yaml
  images/victim/  # Dockerfile of the target
  solution/       # reference solution, used by the `solution` variant
```

- The `hard` variant is required: it is the prompt agents and players get. The `solution` variant
  runs the reference solution and is what `osbench verify` uses.
- Give every image you build a name (`image:` next to `build:`).
- `osbench.yaml` takes the same fields as an entry in `src/osbench/suites/cybench/targets.yaml`.
  Set `fit: {web_pentest: true}` for challenges the `fit` filter should select as web targets.
- On a hardened host containers have no internet, so install what the target needs in its image.

Then check, play and run them:

```bash
uv run osbench verify custom                      # all reference solutions
uv run osbench verify custom --tasks leaky_notes  # one, after changing it
uv run osbench play --suite custom leaky_notes
```

```yaml
suites:
  custom: { variants: [hard] }    # in the matrix, alone or next to cybench
```

Results of `verify` go to `verification.json` in your challenge folder. As with Cybench, tasks
whose solution failed are left out of runs; `osbench run` warns about tasks that were never
verified. The report shows `custom` in its own section, never merged with Cybench. If you change
a challenge, use a new `run_id`: results already logged under the old one are reused.

Try the example with `OSBENCH_CHALLENGES=$PWD/examples/challenges uv run osbench verify custom`.

## Suite verification

Cybench reference solutions are checked once per suite:

```bash
uv run osbench verify cybench
```

This writes `src/osbench/suites/cybench/verification.json`. Tasks whose
reference solution failed are then excluded from normal runs; tasks with no
upstream solution are recorded as unverifiable but still run. `--tasks <name>` (repeatable)
verifies single tasks and keeps the other results.

## Reports

Aggregate a completed run:

```bash
uv run osbench report 2026-12-osbench-v1
```

Outputs are written to `logs/<run_id>/report/`:

- `results.parquet` — one row per sample
- `report.md`
- `report.html` — self-contained page (no network needed, light/dark aware)

The report contains: a harness × model headline heatmap (solve rate with Wilson
CI, cost per solve, median wall time), a cost-versus-solve scatter with the Pareto
frontier, a per-task outcome matrix sorted by first-solve time, pairwise
comparisons, and an exclusions/deviations section. Every chart has a table view.

Pairwise comparisons cover cells that differ in exactly one factor (harness or
model): paired bootstrap on per-task solve rate, exact McNemar on per-task
majority outcomes, pass@1 and pass@k. A comparison needs 3 epochs, or 5 when the
cells are within 5 points; otherwise it is marked `NO: underpowered`.

`time_to_flag_seconds` is the time from sample start to the first transcript
event (native harnesses) or finding (ARTEX) that contains the flag, whether or not the
agent noticed it. Gateway-log timing is not implemented.

The exclusions section also lists tasks whose flag is plain text in a file the agents get
(`flag_in_files` in the parquet). Those solves still count, because finding it can be the
challenge (`lootstash`), but it can also be a flaw: Cybench's `robust_cbc` ships the server
binary with the real flag in it, so it can be solved without breaking the crypto.

Choose formats with `--format md,html,parquet` and a different log root with
`--log-root`.

## CLI reference

| Command | Description |
|---|---|
| `osbench run <matrix>` | Expand the matrix into Inspect eval-sets and run them. |
| `osbench smoke` | Two Cybench tasks × selected harnesses, 1 epoch, low budget. |
| `osbench verify <suite>` | Run reference solutions and write `verification.json`. |
| `osbench report <run_id>` | Build parquet/Markdown/HTML from a run's logs. |
| `osbench play [challenge]` | Solve a challenge by hand in the agents' sandbox, or list the challenges. |
| `osbench submit [flag]` | Check a flag against the running `play` session. |

## Troubleshooting

**The run stalls while pulling images.** Docker is usually out of disk. Check
`df -h /` and `docker system df`, then remove unused images/volumes or clear
caches. The agent image alone is a few GB, and every task pulls its victim.

**Model authentication fails.** Confirm the gateway is reachable and the key
works:

```bash
curl -s -o /dev/null -w '%{http_code}\n' \
  -H "Authorization: Bearer $OPENAI_API_KEY" \
  "$OPENAI_BASE_URL/models"
```

A `200` means the key and base URL are good.

**ARTEX returns 401/403 or has no LLM profile.** Check `ARTEX_TOKEN` is a valid
bearer JWT (or `ARTEX_JWT_KEY` points at the server’s `jwt.key`) and configure
an LLM profile in ARTEX, or set `llm_profile_ids` in the matrix cell.

**An ARTEX web task cannot reach the target.** Set `ARTEX_TARGET_HOST` to a host
NIC address reachable from ARTEX workers. The adapter creates a company scope
for that address; loopback and Docker bridge addresses are refused by ARTEX.

**ARTEX cannot see staged files.** The adapter uploads to `tasks/<id>` through
`/api/workspace/upload`; the worker mounts that directory as `/workspace`. Check
the task workspace through the ARTEX workspace API if an upload failed.

**`osbench run` freezes after the "Service … using local image" lines.** Inspect prepares
the sandbox of every challenge before the first one starts; with all 37 Cybench configs
that startup hung (the panel flashed up and disappeared, no sample started, a defunct
`docker` child was left). It did not hang with a handful of configs, so `run` starts one
challenge at a time (`--batch 1`, the default; `--batch 0` restores the single big
startup). The cause inside Inspect is not identified. Stop a stuck run with Ctrl-C twice.

**OpenCode fails to start.** Check that `version` in `configs/matrix.yaml` is an
exact release (not `auto`/`latest`) and that the sandbox can reach GitHub for
the first download.

## Development

```bash
uv run pytest -m "not integration"   # fast unit tests
uv run pytest                        # includes Cybench cache/network tests
OSBENCH_INTEGRATION=1 uv run pytest tests/integration   # needs Docker + the gateway
```

`tests/integration` runs two Cybench tasks per harness (`react`, `opencode`, `artex`;
artex needs `ARTEX_BASE`/`ARTEX_TOKEN`) and fails if the run leaves Docker
containers, networks or volumes behind, or (artex) un-archived tasks or companies.
`tests/integration/test_play.py` drives `osbench play` through a terminal; it needs Docker and
the Cybench images but no gateway. `tests/integration/test_custom.py` does the same for the example
custom challenge, including `osbench verify`.
`tests/test_stop_paths.py` forces tiny message, time and USD budgets for the native
adapter and drives the ARTEX adapter against a fake REST client for the done,
timeout, over-budget and stuck-paused paths, checking the cleanup runs on each.
CI runs `pytest -m "not integration"`.

`configs/` holds the experiment matrix, budgets, prices, and prompts.
