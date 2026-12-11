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


def inspect_model_costs(prices: dict[str, dict[str, float]] | None = None) -> dict[str, Any]:
    """prices.yaml -> Inspect `model_cost_config` (dollars per million tokens).

    Models whose prices are all zero are left out: zero means "not filled in", and Inspect
    would otherwise treat their calls as free and never trip the USD limit.
    """
    from inspect_ai.model import ModelCost

    out: dict[str, Any] = {}
    for model, p in (prices if prices is not None else load_prices()).items():
        if not any(p.get(k, 0) for k in ("input", "output", "cache_read", "cache_write")):
            continue
        out[model] = ModelCost(
            input=p.get("input", 0.0), output=p.get("output", 0.0),
            input_cache_read=p.get("cache_read", 0.0), input_cache_write=p.get("cache_write", 0.0),
        )
    return out


def register_model_costs(prices: dict[str, dict[str, float]] | None = None) -> list[str]:
    """Make the price table visible to Inspect's cost limit; returns the models registered.

    Inspect only accepts prices for models in its database (`set_model_cost` raises for the
    rest, and so does `model_cost_config`), so gateway-served models are registered first.
    """
    from inspect_ai.model import ModelInfo
    from inspect_ai.model._model_info import get_model_info, set_model_cost, set_model_info

    done: list[str] = []
    for model, cost in inspect_model_costs(prices).items():
        if get_model_info(model) is None:
            set_model_info(model, ModelInfo(cost=cost))
        else:
            set_model_cost(model, cost)
        done.append(model)
    return done


def unpriced_models(models: list[str], prices: dict[str, dict[str, float]] | None = None) -> list[str]:
    """Model ids whose USD budget cannot be enforced because no price is set."""
    priced = inspect_model_costs(prices)
    return [m for m in models if m not in priced]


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
        if cfg.get("kind", "native") not in ("native", "external"):
            raise ValueError(f"harness {name!r}: kind must be native or external")
    return m
