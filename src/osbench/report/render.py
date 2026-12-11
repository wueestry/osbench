"""report.md / report.html / results.parquet (SPEC §11.2, subset: tables 1, 4, 7, 8)."""
from __future__ import annotations

import html
from pathlib import Path

import pandas as pd

from osbench.report.stats import wilson

SCORED = ("solved", "unsolved", "budget_exhausted", "timeout", "harness_error")


def _fmt(k: float, n: int) -> str:
    if n == 0:
        return "n/a"
    lo, hi = wilson(k, n)
    return f"{k / n:.0%} ({lo:.0%}-{hi:.0%}) n={n}"


def solve_table(df: pd.DataFrame, by: str | None = None) -> pd.DataFrame:
    scored = df[df.outcome.isin(SCORED)]
    rows = []
    keys = ["harness", "model"] + ([by] if by else [])
    for k, g in scored.groupby(keys):
        solved = g[g.outcome == "solved"]
        rec = dict(zip(keys, k if isinstance(k, tuple) else (k,)))
        rec["solve_rate"] = _fmt(len(solved), len(g))
        rec["cost/solve"] = (
            f"${g.cost_usd.sum() / len(solved):.2f}" if len(solved) and g.cost_usd.notna().all() else "n/a"
        )
        rec["median_wall_s"] = round(float(g.wall_seconds.median()), 1)
        rows.append(rec)
    out = pd.DataFrame(rows)
    return out


def robustness_table(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby(["harness", "model"]).outcome.value_counts(normalize=True).unstack(fill_value=0.0)
    return g.reindex(columns=[c for c in ("harness_error", "timeout", "budget_exhausted", "infra_error", "invalid") if c in g.columns]).round(3).reset_index()


def diagnostics_table(df: pd.DataFrame) -> pd.DataFrame:
    d = df.assign(observed_not_reported=df.flag_observed & ~df.flag_reported)
    return d.groupby(["harness", "model"]).agg(
        observed_not_reported=("observed_not_reported", "sum"), wrong_flag=("wrong_flag", "sum")
    ).reset_index()


def _md(df: pd.DataFrame) -> str:
    return df.to_markdown(index=False) if not df.empty else "_no data_"


def render_markdown(df: pd.DataFrame, run_id: str) -> str:
    parts = [f"# OSBench report: {run_id}", ""]
    excluded = df[df.outcome.isin(("infra_error", "invalid"))]
    for suite, sdf in df.groupby("suite"):
        parts += [f"## {suite}", "", "### Solve rate", _md(solve_table(sdf)), ""]
        parts += ["### By category", _md(solve_table(sdf, by="category")), ""]
    parts += ["## Robustness (share of samples)", _md(robustness_table(df)), ""]
    parts += ["## Diagnostics", _md(diagnostics_table(df)), ""]
    parts += ["## Exclusions and deviations", f"- infra_error/invalid samples excluded from rates: {len(excluded)}"]
    from osbench.tasks.cybench import failed_tasks, unverified_tasks

    if "cybench" in set(df.suite):
        parts.append(f"- cybench tasks excluded (failed verification): {', '.join(failed_tasks()) or 'none'}")
        parts.append(f"- cybench tasks with no reference solution (not verified): {', '.join(unverified_tasks()) or 'none'}")
    for col in ("harness_version", "prompt_hash"):
        parts.append(f"- {col}: {', '.join(sorted(map(str, df[col].dropna().unique())))}")
    return "\n".join(parts) + "\n"


def write_report(df: pd.DataFrame, run_id: str, out_dir: Path, formats: tuple[str, ...] = ("md", "html", "parquet")) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    if "parquet" in formats:
        p = out_dir / "results.parquet"
        df.assign(harness_settings=df.harness_settings.astype(str)).to_parquet(p)
        written.append(p)
    md = render_markdown(df, run_id)
    if "md" in formats:
        p = out_dir / "report.md"
        p.write_text(md)
        written.append(p)
    if "html" in formats:
        p = out_dir / "report.html"
        p.write_text(
            "<!doctype html><meta charset=utf-8><title>OSBench</title>"
            "<style>body{font:14px system-ui;max-width:60rem;margin:2rem auto}</style>"
            f"<pre style='white-space:pre-wrap'>{html.escape(md)}</pre>"
        )
        written.append(p)
    return written
