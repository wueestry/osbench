"""Loading of configs/*.yaml (matrix, budgets, prices, prompts)."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

CONFIG_DIR = Path(__file__).resolve().parents[2] / "configs"


@dataclass(frozen=True)
class Budget:
    usd: float
    wall_seconds: int
    turns: int


def load_yaml(path: Path) -> Any:
    with open(path) as f:
        return yaml.safe_load(f)


def load_budget(tier: str, path: Path | None = None) -> Budget:
    tiers = load_yaml(path or CONFIG_DIR / "budgets.yaml")["tiers"]
    if tier not in tiers:
        raise KeyError(f"unknown budget tier {tier!r}; have {sorted(tiers)}")
    return Budget(**tiers[tier])


def load_prices(path: Path | None = None) -> dict[str, dict[str, float]]:
    return load_yaml(path or CONFIG_DIR / "prices.yaml").get("models", {})


def ctf_suffix(path: Path | None = None) -> str:
    return (path or CONFIG_DIR / "prompts" / "ctf_suffix.md").read_text().strip()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass
class Matrix:
    run_id: str
    budget_tier: str
    epochs: int
    suites: dict[str, dict[str, Any]]
    models: list[dict[str, Any]]
    harnesses: dict[str, dict[str, Any]]
    max_concurrency: dict[str, int] = field(default_factory=dict)
    sandbox: str = "docker"
    exclude: list[dict[str, Any]] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def config_hash(self) -> str:
        return sha256_text(json.dumps(self.raw, sort_keys=True, default=str))

    @property
    def budget(self) -> Budget:
        return load_budget(self.budget_tier)


def load_matrix(path: Path) -> Matrix:
    raw = load_yaml(path)
    harnesses = raw["harnesses"]
    if isinstance(harnesses, list):  # shorthand: harnesses: [react, opencode]
        harnesses = {h: {} for h in harnesses}
    m = Matrix(
        run_id=raw["run_id"],
        budget_tier=raw.get("budget_tier", "standard"),
        epochs=int(raw.get("epochs", 3)),
        suites=raw["suites"],
        models=raw["models"],
        harnesses=harnesses,
        max_concurrency=raw.get("max_concurrency", {}),
        sandbox=raw.get("sandbox", "docker"),
        exclude=raw.get("exclude", []),
        raw=raw,
    )
    for name, cfg in m.harnesses.items():
        if cfg.get("kind", "native") != "native":
            raise ValueError(
                f"harness {name!r}: only kind=native is implemented so far "
                "(external harnesses Strix/ARTEX are deferred)"
            )
    return m
