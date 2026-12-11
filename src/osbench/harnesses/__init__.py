"""Harness registry (SPEC §5.6). Only native harnesses are implemented so far."""
from __future__ import annotations

from typing import Any

from inspect_ai.solver import Solver

from osbench.config import Budget  # noqa: F401


def build_harness(name: str, cfg: dict[str, Any], budget: "Budget | None" = None) -> Solver:
    """Resolve a matrix harness entry to an Inspect solver."""
    base = name.split("@")[0].split("[")[0]
    attempts = int(cfg.get("attempts", name.split("@")[1] if "@" in name else 1))
    if base == "react":
        from osbench.harnesses import react_baseline

        return react_baseline.build(attempts=attempts)
    if base == "opencode":
        from osbench.harnesses import opencode

        return opencode.build(version=cfg.get("version", ""), attempts=attempts)
    if base == "strix":
        from osbench.harnesses import strix

        opts = {k: v for k, v in cfg.items() if k not in ("kind", "attempts")}
        if "[" in name:  # strix[deep] names its scan mode
            opts["scan_mode"] = name.split("[")[1].rstrip("]")
        return strix.build(budget=budget, **opts)
    if base in ("artex", "hermaeus"):  # hermaeus: audited fork, same API
        from osbench.harnesses import artex

        opts = {k: v for k, v in cfg.items() if k not in ("kind", "attempts")}
        opts.setdefault("flavor", base)
        return artex.build(budget=budget, **opts)
    raise ValueError(f"unknown or not-yet-implemented harness {name!r}")
