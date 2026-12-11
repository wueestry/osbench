"""Pure aggregation behind the report: headline cells, outcome matrix, pairwise table."""
from __future__ import annotations

import itertools
from typing import Any

import numpy as np
import pandas as pd

from osbench.report.stats import pairwise_compare, pareto_front, wilson

SCORED = ("solved", "unsolved", "budget_exhausted", "timeout", "harness_error")
SHORT = {"unsolved": "unsolved", "budget_exhausted": "budget", "timeout": "timeout",
         "harness_error": "harness err"}


def cell_label(harness: str, model: str) -> str:
    return f"{harness} · {model.split('/')[-1]}"


def scored(df: pd.DataFrame) -> pd.DataFrame:
    return df[df.outcome.isin(SCORED)]


def headline_cells(df: pd.DataFrame) -> list[dict[str, Any]]:
    """One record per (harness, model): solve rate with Wilson CI, cost, median wall."""
    out: list[dict[str, Any]] = []
    for (harness, model), g in scored(df).groupby(["harness", "model"]):
        n, k = len(g), int((g.outcome == "solved").sum())
        lo, hi = wilson(k, n)
        costed = g.cost_usd.notna().all()
        total = float(g.cost_usd.sum()) if costed else None
        out.append({
            "harness": harness, "model": model, "n": n, "solved": k, "rate": k / n,
            "ci_lo": lo, "ci_hi": hi,
            "cost_total": total,
            "cost_per_sample": total / n if total is not None else None,
            "cost_per_solve": total / k if (total is not None and k) else None,
            "median_wall_s": float(g.wall_seconds.median()),
            "median_ttf_s": (float(g.time_to_flag_seconds.median())
                             if g.time_to_flag_seconds.notna().any() else None),
        })
    return out


def pareto_cells(cells: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], set[int]]:
    """Cells with a cost, and the indices (into that list) on the cost/solve Pareto frontier."""
    priced = [c for c in cells if c["cost_per_sample"] is not None]
    front = pareto_front([(c["cost_per_sample"], c["rate"]) for c in priced]) if priced else []
    return priced, set(front)


def outcome_matrix(df: pd.DataFrame) -> pd.DataFrame:
    """Rows: tasks sorted by earliest first-solve time (unsolved last). Columns: cells."""
    s = scored(df).assign(cell=lambda d: [cell_label(h, m) for h, m in zip(d.harness, d.model)])
    first = s[s.outcome == "solved"].groupby("task_id").time_to_flag_seconds.min()
    solved_any = set(s[s.outcome == "solved"].task_id)
    tasks = sorted(s.task_id.unique(), key=lambda t: (
        t not in solved_any,
        first.get(t, float("inf")) if pd.notna(first.get(t, np.nan)) else float("inf"),
        t,
    ))
    cols = sorted(s.cell.unique())
    rows = []
    for t in tasks:
        rec: dict[str, Any] = {"task": t}
        for c in cols:
            g = s[(s.task_id == t) & (s.cell == c)]
            if g.empty:
                rec[c] = None
                continue
            k = int((g.outcome == "solved").sum())
            ttf = g.time_to_flag_seconds.dropna()
            other = g[g.outcome != "solved"].outcome.mode()
            rec[c] = {"k": k, "n": len(g),
                      "ttf": float(ttf.median()) if len(ttf) else None,
                      "other": SHORT.get(other.iloc[0]) if len(other) else None}
        rows.append(rec)
    return pd.DataFrame(rows, columns=["task", *cols])


def cell_text(v: dict[str, Any] | None) -> str:
    if not v:
        return "–"
    txt = f"{v['k']}/{v['n']}"
    if v["k"] and v["ttf"] is not None:
        txt += f" · {v['ttf']:.0f}s"
    elif not v["k"] and v["other"]:
        txt += f" · {v['other']}"
    return txt


def pairwise_table(df: pd.DataFrame) -> pd.DataFrame:
    """Compare cells that differ in exactly one factor (harness or model)."""
    s = scored(df)
    cells: dict[tuple[str, str], dict[str, list[bool]]] = {}
    for (h, m, t), g in s.groupby(["harness", "model", "task_id"]):
        cells.setdefault((h, m), {})[t] = [o == "solved" for o in g.sort_values("epoch").outcome]
    rows = []
    for (ka, ka_cells), (kb, kb_cells) in itertools.combinations(sorted(cells.items()), 2):
        if (ka[0] == kb[0]) == (ka[1] == kb[1]):  # differ in both, or in neither
            continue
        la, lb = cell_label(*ka), cell_label(*kb)
        try:
            r = pairwise_compare({la: ka_cells, lb: kb_cells}, la, lb)
        except ValueError:
            continue
        rows.append(r)
    return pd.DataFrame(rows)
