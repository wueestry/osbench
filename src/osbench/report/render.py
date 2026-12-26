"""report.md / report.html / results.parquet."""
from __future__ import annotations

import html
from pathlib import Path

import pandas as pd

from osbench.report import summary, viz
from osbench.report.human import NOTE as HUMAN_NOTE, human_table
from osbench.report.stats import wilson
from osbench.tasks.common import SuiteError
from osbench.tasks.suite import SUITES, get_suite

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
            viz.usd(g.cost_usd.sum() / len(solved)) if len(solved) and g.cost_usd.notna().all() else "n/a"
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


def headline_table(df: pd.DataFrame) -> pd.DataFrame:
    """Rows = harness, columns = model; each cell: rate, cost/solve, median wall."""
    cells = summary.headline_cells(df)
    if not cells:
        return pd.DataFrame()
    models = sorted({c["model"] for c in cells})
    by = {(c["harness"], c["model"]): c for c in cells}
    rows = []
    for h in sorted({c["harness"] for c in cells}):
        rec = {"harness": h}
        for m in models:
            c = by.get((h, m))
            rec[m.split("/")[-1]] = (
                "–" if not c else f"{c['rate']:.0%} ({c['ci_lo']:.0%}-{c['ci_hi']:.0%}) · "
                f"{viz.usd(c['cost_per_solve'])}/solve · {c['median_wall_s']:.0f}s"
            )
        rows.append(rec)
    return pd.DataFrame(rows)


PAIR_COLS = {
    "a": "A", "b": "B", "tasks": "tasks", "epochs": "epochs", "diff": "A-B solve rate",
    "ci_lo": "CI lo", "ci_hi": "CI hi", "mcnemar_p": "McNemar p", "pass@1_a": "pass@1 A",
    "pass@1_b": "pass@1 B", "pass@k_a": "pass@k A", "pass@k_b": "pass@k B", "k": "k",
    "required_epochs": "epochs needed", "enough_epochs": "enough epochs",
}


def pairwise_display(df: pd.DataFrame) -> pd.DataFrame:
    p = summary.pairwise_table(df)
    if p.empty:
        return p
    p = p[list(PAIR_COLS)].rename(columns=PAIR_COLS)
    for c in ("A-B solve rate", "CI lo", "CI hi", "pass@1 A", "pass@1 B", "pass@k A", "pass@k B"):
        p[c] = p[c].map(lambda x: f"{x:+.0%}" if c == "A-B solve rate" else f"{x:.0%}")
    p["McNemar p"] = p["McNemar p"].map(lambda x: f"{x:.3f}")
    p["enough epochs"] = p["enough epochs"].map(lambda x: "yes" if x else "NO: underpowered")
    return p


def deviations_table(df: pd.DataFrame) -> pd.DataFrame:
    """Settings the matrix asked for that a harness did not (or may not) apply."""
    import json

    if "deviations" not in df:
        return pd.DataFrame()
    rows: dict[tuple, int] = {}
    for h, m, raw in zip(df.harness, df.model, df.deviations):
        for d in json.loads(raw or "[]"):
            key = (h, m, d["setting"], str(d["requested"]), d["status"], d["detail"])
            rows[key] = rows.get(key, 0) + 1
    cols = ["harness", "model", "setting", "requested", "status", "detail"]
    return pd.DataFrame([dict(zip(cols, k), samples=n) for k, n in sorted(rows.items())])


def settings_table(df: pd.DataFrame) -> pd.DataFrame:
    import json

    if "generation_settings" not in df:
        return pd.DataFrame()
    seen = df.assign(s=df.generation_settings.map(lambda x: x or "{}")).groupby(["model", "s"]).size().reset_index()
    return pd.DataFrame(
        [{"model": m, "requested settings": ", ".join(f"{k}={v}" for k, v in json.loads(s).items()) or "provider defaults"}
         for m, s, _ in seen.itertuples(index=False)]
    )


def exclusion_lines(df: pd.DataFrame) -> list[str]:
    excluded = df[df.outcome.isin(("infra_error", "invalid"))]
    lines = [
        f"- infra_error samples excluded from rates: {int((df.outcome == 'infra_error').sum())}",
        f"- invalid samples (flag leaked into the prompt): {int((df.outcome == 'invalid').sum())}",
    ]
    if len(excluded):
        by = excluded.groupby(["harness", "model"]).size()
        lines.append("- excluded per cell: " + ", ".join(f"{h}/{m.split('/')[-1]}: {n}" for (h, m), n in by.items()))
    for name in SUITES:
        if name in set(df.suite):
            try:
                s = get_suite(name)
                new = s.never_verified()
            except SuiteError as ex:  # e.g. the report is built where the challenges are not
                lines.append(f"- {name} verification status not available: {str(ex).splitlines()[0]}")
                continue
            if new:
                lines.append(f"- {name} tasks never verified: {', '.join(new)}")
            lines.append(f"- {name} tasks excluded (failed verification): {', '.join(s.failed_tasks()) or 'none'}")
            lines.append(f"- {name} tasks with no reference solution (not verified): {', '.join(s.unverified_tasks()) or 'none'}")
    lines += _flag_in_files_lines(df)
    if "prompt_hash" in df:
        by_task = df.groupby([c for c in ("suite", "task_id", "variant") if c in df], dropna=False).prompt_hash.nunique()
        lines.append(f"- prompt_hash: {df.prompt_hash.nunique()} distinct (per sample in results.parquet)")
        if mixed := sorted({i[1] for i in by_task[by_task > 1].index}):
            lines.append(f"- DEVIATION: samples of the same task had different prompts: {', '.join(mixed)}")
    for col in ("harness_version", "wire_format"):
        vals = sorted(map(str, df[col].dropna().unique())) if col in df else []
        lines.append(f"- {col}: {', '.join(vals) or 'n/a'}")
    by_h = df.dropna(subset=["wire_format"]).groupby("harness").wire_format.agg(lambda s: ", ".join(sorted(set(s))))
    if by_h.nunique() > 1:
        lines.append("- DEVIATION: harnesses use different wire formats (" +
                     "; ".join(f"{h}: {w}" for h, w in by_h.items()) + ")")
    if "time_to_flag_seconds" in df and df.time_to_flag_seconds.isna().all():
        lines.append("- time_to_flag unavailable for every solved sample")
    lines.append("- time_to_flag: when the flag first appeared, noticed or not; native from transcript timestamps, "
                 "external from finding timestamps (gateway-log timing not implemented)")
    return lines


def _flag_in_files_lines(df: pd.DataFrame) -> list[str]:
    if "flag_in_files" not in df:
        return []
    lines = []
    known = df[df.flag_in_files.notna()]
    if tasks := sorted(set(known[known.flag_in_files.astype(bool)].task_id)):
        lines.append("- CHECK: the flag is plain text in a file the agents get, so a solve may not show the intended "
                     f"skill (still counted; can be how the challenge is meant): {', '.join(tasks)}")
    if n := df[df.flag_in_files.isna()].task_id.nunique():
        lines.append(f"- flag in the agents' files: not checked for {n} tasks, their files are not on this machine")
    return lines


def render_markdown(df: pd.DataFrame, run_id: str, human: pd.DataFrame | None = None) -> str:
    parts = [f"# OSBench report: {run_id}", ""]
    for suite, sdf in df.groupby("suite"):
        parts += [f"## {suite}", "", "### Headline (solve rate · cost/solve · median wall)", _md(headline_table(sdf)), ""]
        parts += ["### Solve rate", _md(solve_table(sdf)), ""]
        parts += ["### By category", _md(solve_table(sdf, by="category")), ""]
        m = summary.outcome_matrix(sdf)
        shown = m.copy()
        for c in shown.columns[1:]:
            shown[c] = shown[c].map(lambda v: summary.cell_text(v) if isinstance(v, dict) else "–")
        parts += ["### Per-task outcomes (sorted by first-solve time)", _md(shown), ""]
        parts += ["### Pairwise comparisons (cells differing in one factor)", _md(pairwise_display(sdf)), ""]
        played = human_table(df, human, suite)
        if not played.empty:
            parts += ["### Human baseline", HUMAN_NOTE, "", _md(played), ""]
    parts += ["## Robustness (share of samples)", _md(robustness_table(df)), ""]
    parts += ["## Diagnostics", _md(diagnostics_table(df)), ""]
    parts += ["## Generation settings", _md(settings_table(df)), ""]
    parts += ["## Settings not equalised across harnesses", _md(deviations_table(df)), ""]
    parts += ["## Exclusions and deviations", *exclusion_lines(df)]
    return "\n".join(parts) + "\n"


def render_html(df: pd.DataFrame, run_id: str, human: pd.DataFrame | None = None) -> str:
    esc = viz.esc
    body = [f"<h1>OSBench report: {esc(run_id)}</h1>"]
    for suite, sdf in df.groupby("suite"):
        cells = summary.headline_cells(sdf)
        priced, front = summary.pareto_cells(cells)
        matrix = summary.outcome_matrix(sdf)
        body += [
            f"<h2>{esc(suite)}</h2>",
            "<h3>Headline: solve rate by harness and model</h3>",
            "<p class=note>Fill = solve rate; text = rate, cost per solve, median wall time. Hover for the 95% Wilson interval.</p>",
            viz.headline_heatmap(cells),
            "<details><summary>Table view</summary>" + viz.table_html(headline_table(sdf)) + "</details>",
            "<h3>Cost versus solve rate</h3>",
            viz.cost_scatter(priced, front),
            "<details><summary>Table view</summary>" + viz.table_html(
                pd.DataFrame([{**{k: c[k] for k in ("harness", "model", "n", "solved", "rate", "cost_per_sample", "cost_per_solve")},
                               "frontier": i in front} for i, c in enumerate(priced)]),
                {"rate": "{:.0%}", "cost_per_sample": "${:.4f}", "cost_per_solve": "${:.4f}"}) + "</details>",
            "<h3>Per-task outcomes</h3><p class=note>Sorted by earliest first solve; unsolved tasks last. "
            "Cells: solved/epochs, median time until the flag first appeared, or the dominant failure.</p>",
            viz.outcome_matrix_html(matrix),
            "<h3>Pairwise comparisons</h3><p class=note>Cells that differ in exactly one factor. Difference = paired bootstrap on "
            "per-task solve rate (95% CI); McNemar on per-task majority outcome. Needs 3 epochs, or 5 when within 5 points.</p>",
            viz.table_html(pairwise_display(sdf)),
            "<h3>By category</h3>", viz.table_html(solve_table(sdf, by="category")),
        ]
        played = human_table(df, human, suite)
        if not played.empty:
            body += [f"<h3>Human baseline</h3><p class=note>{esc(HUMAN_NOTE.replace(chr(96), ""))}</p>", viz.table_html(played)]
    body += [
        "<h2>Robustness (share of samples)</h2>", viz.table_html(robustness_table(df)),
        "<h2>Diagnostics</h2>", viz.table_html(diagnostics_table(df)),
        "<h2>Generation settings</h2>", viz.table_html(settings_table(df)),
        "<h2>Settings not equalised across harnesses</h2><p class=note>Requested in the matrix but not applied (or not "
        "verifiably applied) by the harness. Read cost and solve-rate differences with these in mind.</p>",
        viz.table_html(deviations_table(df)),
        "<h2>Exclusions and deviations</h2><ul>" + "".join(f"<li>{esc(l[2:])}</li>" for l in exclusion_lines(df)) + "</ul>",
    ]
    return (
        "<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>OSBench report: {esc(run_id)}</title><style>{viz.CSS}</style>"
        f"<body>{''.join(body)}<div id=tip role=tooltip></div><script>{viz.JS}</script></body></html>"
    )


def write_report(df: pd.DataFrame, run_id: str, out_dir: Path, formats: tuple[str, ...] = ("md", "html", "parquet"),
                 human: pd.DataFrame | None = None) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    if "parquet" in formats:
        p = out_dir / "results.parquet"
        df.assign(harness_settings=df.harness_settings.astype(str)).to_parquet(p)
        written.append(p)
    if "md" in formats:
        p = out_dir / "report.md"
        p.write_text(render_markdown(df, run_id, human))
        written.append(p)
    if "html" in formats:
        p = out_dir / "report.html"
        p.write_text(render_html(df, run_id, human))
        written.append(p)
    return written
