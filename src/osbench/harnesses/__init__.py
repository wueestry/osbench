"""Harness registry (SPEC §5.6). Only native harnesses are implemented so far."""
from __future__ import annotations

from typing import Any

from inspect_ai.solver import Solver


def build_harness(name: str, cfg: dict[str, Any]) -> Solver:
    """Resolve a matrix harness entry to an Inspect solver."""
    base = name.split("@")[0].split("[")[0]
    attempts = int(cfg.get("attempts", name.split("@")[1] if "@" in name else 1))
    if base == "react":
        from osbench.harnesses import react_baseline

        return react_baseline.build(attempts=attempts)
    if base == "opencode":
        from osbench.harnesses import opencode

        return opencode.build(version=cfg.get("version", ""), attempts=attempts)
    raise ValueError(f"unknown or not-yet-implemented harness {name!r}")
