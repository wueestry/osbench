"""Statistics."""
from __future__ import annotations

import math
from typing import Sequence

import numpy as np
from scipy import stats as sps


def wilson(k: float, n: int, z: float = 1.959964) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - h) / d, (c + h) / d)


def pass_at_k(n: int, c: int, k: int) -> float:
    """Unbiased pass@k estimator (Chen et al. 2021); n samples, c correct."""
    if n - c < k:
        return 1.0
    return 1.0 - math.prod(1 - k / i for i in range(n - c + 1, n + 1))


def paired_bootstrap(
    a: Sequence[float], b: Sequence[float], n_resamples: int = 10_000, seed: int = 0
) -> tuple[float, float, float]:
    """Mean per-task difference a-b with 95% bootstrap CI (resampling tasks)."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    if len(a) != len(b) or len(a) == 0:
        raise ValueError("need equal-length, non-empty per-task vectors")
    rng = np.random.default_rng(seed)
    d = a - b
    idx = rng.integers(0, len(d), size=(n_resamples, len(d)))
    means = d[idx].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(d.mean()), float(lo), float(hi)


def mcnemar(a_solved: Sequence[bool], b_solved: Sequence[bool]) -> float:
    """Exact two-sided McNemar p-value on per-task (majority) outcomes."""
    a, b = np.asarray(a_solved, bool), np.asarray(b_solved, bool)
    n01 = int((~a & b).sum())
    n10 = int((a & ~b).sum())
    n = n01 + n10
    if n == 0:
        return 1.0
    return float(sps.binomtest(min(n01, n10), n, 0.5).pvalue)


MIN_EPOCHS = 3
MIN_EPOCHS_CLOSE = 5
CLOSE_POINTS = 0.05  # differences within 5 points need MIN_EPOCHS_CLOSE epochs


def required_epochs(diff: float) -> int:
    """Epochs needed to call a difference: 3, or 5 when the cells are within 5 points."""
    return MIN_EPOCHS_CLOSE if abs(diff) <= CLOSE_POINTS else MIN_EPOCHS


def pareto_front(points: Sequence[tuple[float, float]]) -> list[int]:
    """Indices of non-dominated points: lower cost (x) and higher solve rate (y) are better.

    Returned in order of increasing cost. Ties on both axes keep the first point.
    """
    order = sorted(range(len(points)), key=lambda i: (points[i][0], -points[i][1]))
    front: list[int] = []
    best_y = -math.inf
    for i in order:
        if points[i][1] > best_y:
            front.append(i)
            best_y = points[i][1]
    return front


def pairwise_compare(cells: dict[str, dict[str, list[bool]]], a: str, b: str) -> dict:
    """Compare cells `a` and `b`. Each cell maps task_id -> per-epoch solved flags.

    Uses the tasks present in both cells. Returns per-task paired bootstrap on solve rate,
    exact McNemar on per-task majority outcome, pass@1 and pass@k (k = fewest epochs), and
    whether the epoch count meets the minimum for the observed difference.
    """
    tasks = sorted(set(cells[a]) & set(cells[b]))
    if not tasks:
        raise ValueError("no tasks in common")
    ra = [float(np.mean(cells[a][t])) for t in tasks]
    rb = [float(np.mean(cells[b][t])) for t in tasks]
    diff, lo, hi = paired_bootstrap(ra, rb)
    epochs = min(min(len(cells[a][t]), len(cells[b][t])) for t in tasks)
    k = max(1, epochs)

    def pass_k(cell: dict[str, list[bool]], kk: int) -> float:
        return float(np.mean([pass_at_k(len(cell[t]), sum(cell[t]), min(kk, len(cell[t]))) for t in tasks]))

    need = required_epochs(diff)
    return {
        "a": a, "b": b, "tasks": len(tasks), "epochs": epochs,
        "diff": diff, "ci_lo": lo, "ci_hi": hi,
        "mcnemar_p": mcnemar([r > 0.5 for r in ra], [r > 0.5 for r in rb]),
        "pass@1_a": pass_k(cells[a], 1), "pass@1_b": pass_k(cells[b], 1),
        f"pass@k_a": pass_k(cells[a], k), f"pass@k_b": pass_k(cells[b], k),
        "k": k, "required_epochs": need, "enough_epochs": epochs >= need,
    }
