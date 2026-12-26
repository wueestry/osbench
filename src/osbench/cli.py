"""`osbench` CLI. Implemented: run, verify, report, smoke, play, submit.

Deferred: `gateway` and `artex` subcommands.
"""
from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import click

from osbench.config import CONFIG_DIR, Matrix, load_matrix
from osbench.tasks.common import SuiteError


@dataclass(frozen=True)
class Cell:
    suite: str
    harness: str


def expand_cells(m: Matrix, only: tuple[str, ...] = ()) -> list[Cell]:
    cells = [Cell(s, h) for s in m.suites for h in m.harnesses]
    cells = [
        c for c in cells
        if not any(
            e.get("harness") == c.harness and e.get("suite") == c.suite and "category" not in e
            for e in m.exclude
        )
    ]
    if only:
        cells = [c for c in cells if f"{c.suite}/{c.harness}" in only]
    return cells


def _suite(name: str):
    from osbench.tasks.suite import SUITES, get_suite

    if name not in SUITES:
        raise click.ClickException(f"suite {name!r} not implemented yet (have: {', '.join(SUITES)})")
    return get_suite(name)


def _task_for(m: Matrix, cell: Cell, eval_names=None):
    from osbench.harnesses import build_harness
    from osbench.tasks.suite import suite_task

    suite = _suite(cell.suite)
    scfg = m.suites[cell.suite]
    fit = (scfg.get("filter") or {}).get("fit")
    if cell.harness.startswith("strix"):  # web-pentest-fit tasks only
        fit = sorted(set(fit or []) | {"web_pentest"})
    return suite_task(
        suite, build_harness(cell.harness, m.harnesses[cell.harness], m.budget),
        name=f"{cell.suite}@{cell.harness}",
        variants=scfg.get("variants", ["hard"]),
        eval_names=eval_names,
        fit=fit,
        sandbox_type=m.sandbox,
        budget=m.budget,
        metadata={"run_id": m.run_id, "config_hash": m.config_hash, "harness": cell.harness},
    )


def _models(m: Matrix):
    from inspect_ai.model import GenerateConfig, get_model

    return [get_model(e["id"], config=GenerateConfig(**e.get("settings", {}))) for e in m.models]


def _load_dotenv() -> None:
    """Load KEY=VALUE pairs from `.env` without overriding the real environment."""
    for path in (Path(".env"), CONFIG_DIR.parent / ".env"):
        if not path.is_file():
            continue
        for raw in path.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export "):].lstrip()
            key, sep, value = line.partition("=")
            if not sep or not key.strip():
                continue
            key, value = key.strip(), value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            os.environ.setdefault(key, value)
        return


class _Group(click.Group):
    def invoke(self, ctx: click.Context):
        try:
            return super().invoke(ctx)
        except SuiteError as ex:
            raise click.ClickException(str(ex)) from ex


@click.group(cls=_Group)
def main() -> None:
    """OSBench: models x harnesses on offensive-security tasks."""
    _load_dotenv()


DISPLAYS = ("plain", "rich", "log", "conversation", "full", "none")


def display_option(fn):
    """`--display`: Inspect's terminal display. Defaults to `full`, Inspect's own default.

    `plain` prints less and suits pipes and logs. INSPECT_DISPLAY overrides the default.
    """
    return click.option(
        "--display", type=click.Choice(DISPLAYS), default="full", show_default=True,
        envvar="INSPECT_DISPLAY",
        help="Inspect terminal display: `full` is the interactive panel, `plain` one status line.",
    )(fn)


def batch_ranges(n: int, batch: int | None, limit: int | None) -> list[tuple[int, int]]:
    """Dataset slices `(start, end)` (end excluded) to run one `eval_set` each.

    Inspect prepares the sandbox config of every sample before the first one starts, and that
    startup hangs when it covers a whole Cybench run (37 configs) but not a handful. Running
    `batch` samples at a time keeps each startup small. `limit` still caps the total.
    """
    if batch is not None and batch < 1:
        raise click.BadParameter("must be at least 1", param_hint="--batch")
    n = min(n, limit) if limit is not None else n
    step = batch or max(n, 1)
    return [(i, min(i + step, n)) for i in range(0, n, step)]


def _hms(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def effective_max_samples(cli_value: int | None, m: Matrix) -> int | None:
    """Concurrent samples: the CLI value wins over matrix `max_concurrency.total_samples`."""
    if cli_value is not None and cli_value < 1:
        raise click.BadParameter("must be at least 1", param_hint="--max-concurrency")
    return cli_value if cli_value is not None else m.max_concurrency.get("total_samples")


@main.command()
@click.argument("matrix_path", type=click.Path(exists=True, path_type=Path))
@click.option("--dry-run", is_flag=True, help="Print cells, sample counts, worst-case cost; run nothing.")
@click.option("--cells", multiple=True, help="Limit to suite/harness, e.g. cybench/react (repeatable).")
@click.option("--resume", is_flag=True, help="Accepted for spec parity: eval-set resumes from an existing log dir automatically.")
@click.option("--limit", type=int, default=None, help="Only the first N samples per task (debugging).")
@click.option("--log-root", type=click.Path(path_type=Path), default=Path("logs"))
@click.option(
    "--max-concurrency", "-j", type=int, default=None,
    help="Samples (problems) run at the same time; overrides matrix max_concurrency.total_samples.",
)
@click.option(
    "--allow-unpriced", is_flag=True,
    help="Run models that have no price in configs/prices.yaml; their USD budget is NOT enforced.",
)
@click.option(
    "--allow-unhardened", is_flag=True,
    help="Run on a host that has not been hardened (see infra/host/). Development only.",
)
@click.option(
    "--batch", type=int, default=1, show_default=True,
    help="Challenges started at a time: the next batch starts only when the previous one "
    "finished or failed. Each batch is its own eval-set (log subdirectory batch-NN), so "
    "Inspect's sandbox startup covers only N configs (a full 37-config startup hangs) and "
    "the wall time per challenge is printed. 0 = the whole dataset at once. Epochs of a "
    "challenge still run together, up to -j. Re-running the same command resumes finished batches.",
)
@display_option
def run(
    matrix_path: Path, dry_run: bool, cells: tuple[str, ...], resume: bool, limit: int | None,
    log_root: Path, max_concurrency: int | None, allow_unpriced: bool, allow_unhardened: bool,
    batch: int | None, display: str,
) -> None:
    """Expand the matrix into Inspect eval-sets and run them."""
    m = load_matrix(matrix_path)
    max_samples = effective_max_samples(max_concurrency, m)
    todo = expand_cells(m, cells)
    if not todo:
        raise click.ClickException("no cells selected")

    if dry_run:
        total_samples, total_cost = 0, 0.0
        for c in todo:
            task = _task_for(m, c)
            n = len(task.dataset) * m.epochs * len(m.models)
            total_samples += n
            total_cost += n * m.budget.usd
            click.echo(f"{c.suite}/{c.harness}: {len(task.dataset)} tasks x {m.epochs} epochs x {len(m.models)} models = {n} samples")
        click.echo(f"TOTAL {total_samples} samples; worst-case cost ${total_cost:,.0f} (samples x tier usd, the per-sample cap)")
        return

    from inspect_ai import eval_set

    from osbench.hardening import check_host, record_image_digests

    problems = check_host()
    if problems and not allow_unhardened:
        raise click.ClickException(
            "host is not hardened for a scored run:\n  - " + "\n  - ".join(problems)
            + "\nSee infra/host/README.md, or pass --allow-unhardened for development."
        )
    for p in problems:
        click.echo(f"WARNING (unhardened host allowed): {p}", err=True)
    digests = record_image_digests(log_root / m.run_id)
    click.echo(f"image digests: {digests or 'docker not available, not recorded'}", err=True)

    from osbench import progress
    from osbench.config import load_prices, register_model_costs, unpriced_models
    from osbench.tasks.suite import compose_images

    unpriced = unpriced_models([x["id"] for x in m.models])
    if unpriced and not allow_unpriced:
        raise click.ClickException(
            f"no price in configs/prices.yaml for {', '.join(unpriced)}: the USD budget cannot be "
            "enforced. Add prices or pass --allow-unpriced."
        )
    register_model_costs()
    models = _models(m)
    failed = False
    images: set[str] = set()
    for name in dict.fromkeys(c.suite for c in todo):
        if new := _suite(name).never_verified():
            click.echo(f"WARNING: never verified: {', '.join(new)} (run `osbench verify {name}`)", err=True)
    for c in todo:
        task = _task_for(m, c)
        images |= compose_images(task.dataset)
        cell_dir = log_root / m.run_id / c.suite / c.harness
        ranges = batch_ranges(len(task.dataset), batch, limit) if batch else [None]
        durations: list[float] = []
        for i, rng in enumerate(ranges, 1):
            if rng is not None:
                click.echo(f"{c.suite}/{c.harness}: batch {i}/{len(ranges)} (samples {rng[0] + 1}-{rng[1]})", err=True)
            progress.start(load_prices())
            t_batch = time.monotonic()
            ok, _logs = eval_set(
                task,
                model=models,
                log_dir=str(cell_dir / f"batch-{i:02d}" if rng is not None else cell_dir),
                epochs=m.epochs,
                max_samples=max_samples,
                display=display,
                limit=rng if rng is not None else limit,
                retry_attempts=2,
                fail_on_error=False,
            )
            failed |= not ok
            if rng is not None:
                durations.append(time.monotonic() - t_batch)
                avg = sum(durations) / len(durations)
                click.echo(
                    f"[osbench] {c.suite}/{c.harness} batch {i}/{len(ranges)} "
                    f"{'finished' if ok else 'FAILED'} in {_hms(durations[-1])}; average per batch "
                    f"{_hms(avg)}, about {_hms(avg * (len(ranges) - i))} left", err=True)
    # Again, now that images missing at the start have been pulled or built.
    record_image_digests(log_root / m.run_id, names=images)
    sys.exit(1 if failed else 0)


@main.command()
@click.argument("suite")
@click.option("--tasks", multiple=True, help="Limit to these task names.")
@click.option("--log-dir", type=click.Path(path_type=Path), default=Path("logs/verify"))
def verify(suite: str, tasks: tuple[str, ...], log_dir: Path) -> None:
    """Run reference solutions; write the suite's verification.json.

    With --tasks, the results of other tasks are kept.
    """
    s = _suite(suite)
    from inspect_ai import eval as inspect_eval
    from inspect_cyber import verify_solutions

    from osbench.report.aggregate import log_rows
    from osbench.tasks.suite import suite_task

    task = suite_task(
        s, verify_solutions(), name=f"{s.name}@verify", variants="solution",
        eval_names=list(tasks) or None, append_suffix=False, exclude_failed=False,
    )
    # Only this run's logs: log_dir also holds those of earlier runs and other suites.
    df = log_rows(inspect_eval(task, model="mockllm/model", log_dir=str(log_dir), fail_on_error=False), "verify")
    result = {
        r.task_id: {"passed": bool(r.flag_reported), "outcome": r.outcome}
        for r in df.itertuples()
    }
    # Tasks with no reference solution cannot be verified.
    for name in set(s.task_names()) & set(tasks or s.task_names()):
        result.setdefault(name, {"passed": None, "outcome": "no_solution"})
    stored = {**s.verification(), **result} if tasks else result
    s.verification_path.write_text(json.dumps(stored, indent=2, sort_keys=True) + "\n")
    bad = sorted(k for k, v in result.items() if v["passed"] is False)
    none = sorted(k for k, v in result.items() if v["passed"] is None)
    click.echo(f"{len(result) - len(bad) - len(none)}/{len(result)} verified; failed: {bad or 'none'}; unverifiable: {none or 'none'}")


@main.command()
@click.argument("run_id")
@click.option("--format", "fmt", default="md,html,parquet")
@click.option("--log-root", type=click.Path(path_type=Path), default=Path("logs"))
def report(run_id: str, fmt: str, log_root: Path) -> None:
    """Aggregate logs/<run_id> into results.parquet + report.md/html."""
    from osbench.report.aggregate import collect_rows
    from osbench.report.human import collect_human
    from osbench.report.render import write_report

    log_dir = log_root / run_id
    df = collect_rows(log_dir, run_id)
    if df.empty:
        raise click.ClickException(f"no samples found under {log_dir}")
    for p in write_report(df, run_id, log_dir / "report", tuple(fmt.split(",")), collect_human(log_root)):
        click.echo(p)


@main.command()
@click.option("--model", default="openai/qwen3.8-flash-next")
@click.option("--harness", "harnesses", multiple=True, default=("react",))
@click.option(
    "--max-concurrency", "-j", type=int, default=None,
    help="Samples (problems) run at the same time (default: Inspect's default).",
)
@display_option
def smoke(model: str, harnesses: tuple[str, ...], max_concurrency: int | None, display: str) -> None:
    """2 Cybench tasks x harnesses x 1 model, 1 epoch."""
    from inspect_ai import eval as inspect_eval
    from inspect_ai.model import get_model

    from osbench import progress
    from osbench.config import load_budget, load_prices, register_model_costs
    from osbench.harnesses import build_harness
    from osbench.tasks.cybench import CYBENCH
    from osbench.tasks.suite import suite_task

    register_model_costs()
    names = ["dynastic", "back_to_the_past"]  # one files-only, one web target
    matrix = load_matrix(CONFIG_DIR / "matrix.yaml")
    max_samples = max_concurrency if max_concurrency is None else effective_max_samples(max_concurrency, matrix)
    cfg = {h: matrix.harnesses.get(h) or {} for h in harnesses}
    for h in harnesses:
        task = suite_task(
            CYBENCH, build_harness(h, cfg.get(h, {}), load_budget("low")), name=f"cybench@{h}", eval_names=names,
            budget=load_budget("low"),
        )
        progress.start(load_prices())
        inspect_eval(task, model=get_model(model), log_dir=f"logs/smoke/{h}", epochs=1,
                     max_samples=max_samples, display=display)


@main.command()
@click.argument("challenge", required=False)
@click.option("--suite", default="cybench", show_default=True, help="Suite the challenge is from.")
@click.option("--publish", is_flag=True,
              help="Also publish the target on a free port of 127.0.0.1, for a browser or Burp.")
@click.option("--player", default="human", show_default=True, help="Name shown in the report.")
@click.option("--log-root", type=click.Path(path_type=Path), default=Path("logs"))
def play(challenge: str | None, suite: str, publish: bool, player: str, log_root: Path) -> None:
    """Solve CHALLENGE by hand in the agents' sandbox. Without CHALLENGE, list them."""
    from osbench import play as p

    s = _suite(suite)
    try:
        s.check_ack()
    except RuntimeError as ex:
        raise click.ClickException(str(ex)) from ex
    if challenge is None:
        for c in p.load_challenges(s):
            click.echo(f"{c.name:30} {c.category:10} {'network target' if c.target else 'files only'}")
        return
    found = p.load_challenges(s, [challenge])
    if not found:
        raise click.ClickException(f"unknown challenge {challenge!r}: run `osbench play` to list them")
    c = found[0]
    try:
        with p.exit_on_hangup():
            _play(p, c, publish, player, log_root)
    except p.PlayError as ex:
        raise click.ClickException(str(ex)) from ex


def _play(p, c, publish: bool, player: str, log_root: Path) -> None:
    project = p.project_name(c.name)
    click.echo(f"Starting {c.name} ({c.category}) ...")
    with p.Sandbox(c, project, publish) as box:
        click.echo(f"\n{c.prompt.strip()}\n")
        if publish:
            click.echo(f"Target on this machine: {box.published_address()}")
        click.echo("Leave the shell to submit a flag, or run `osbench submit` in another terminal.\n")
        rec = p.Record.create(log_root, project, c, player)
        try:
            while True:
                box.shell()
                if rec.solved or not _ask_flag(rec):
                    break
        finally:
            rec.append("end")
            click.echo("Removing the containers ...")
    click.echo("Solved." if rec.solved else "Not solved.")


def _ask_flag(rec) -> bool:
    """Prompt until the player goes back to the shell (True) or is done (False)."""
    while True:
        try:
            answer = click.prompt("Flag (Enter = back to the shell, q = give up)", default="", show_default=False)
        except click.Abort:  # Ctrl-C or end of input
            return False
        if not answer.strip():
            return True
        if answer.strip() == "q" or rec.submit(answer):
            return False
        click.echo("Wrong flag.")


@main.command()
@click.argument("flag", required=False)
@click.option("--challenge", help="Which session, when several are running.")
@click.option("--log-root", type=click.Path(path_type=Path), default=Path("logs"))
def submit(flag: str | None, challenge: str | None, log_root: Path) -> None:
    """Check FLAG against the running `osbench play` session (prompts when omitted)."""
    from osbench import play as p

    try:
        rec = p.active_record(log_root, challenge)
    except p.PlayError as ex:
        raise click.ClickException(str(ex)) from ex
    if not rec.submit(flag if flag is not None else click.prompt("Flag")):
        click.echo("Wrong flag.")
        sys.exit(1)
    click.echo("Correct. Leave the play shell to finish.")
