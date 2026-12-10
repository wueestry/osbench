"""Common adapter types (SPEC §5.1).

Native harnesses (react, OpenCode) run under Inspect and need no HarnessResult
blob: usage/turns come from the Inspect log. The dataclasses below define the
contract that the (deferred) external adapters (Strix, ARTEX) will fill in.
"""
from __future__ import annotations

import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal, Protocol

Status = Literal["completed", "budget_exhausted", "timeout", "harness_error", "infra_error"]


class InfraError(RuntimeError):
    """Sandbox/gateway failure. Adapters re-raise these so Inspect retries the sample."""


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    n_calls: int = 0


@dataclass
class HarnessResult:
    final_text: str
    reported_texts: list[str] = field(default_factory=list)
    observed_paths: list[Path] = field(default_factory=list)
    status: Status = "completed"
    usage: Usage = field(default_factory=Usage)
    wall_seconds: float = 0.0
    turns: int | None = None
    tool_calls: int | None = None
    findings: list[dict] = field(default_factory=list)
    harness_version: str = ""
    native_log: Path | None = None

    def to_metadata(self, max_text: int = 20_000) -> dict:
        d = asdict(self)
        d["final_text"] = self.final_text[:max_text]
        d["reported_texts"] = [t[:max_text] for t in self.reported_texts]
        d["observed_paths"] = [str(p) for p in self.observed_paths]
        d["native_log"] = str(self.native_log) if self.native_log else None
        return d


@dataclass
class SampleContext:
    prompt: str
    budget: "Budget"  # noqa: F821
    scratch_dir: Path
    sample_id: str
    epoch: int
    model_alias: str | None = None
    gateway_key: str | None = None
    target: "TaskTarget | None" = None  # noqa: F821
    source_dir: Path | None = None  # whitebox: a *copy* of the source tree
    model: str = ""  # "provider/name" of the cell's model
    wall_seconds: int | None = None  # defaults to budget.wall_seconds


class ExternalHarness(Protocol):
    name: str

    async def preflight(self) -> None: ...
    async def run(self, ctx: SampleContext) -> HarnessResult: ...


def copy_artifacts(
    paths: list[Path | None], dest_root: Path, eval_id: str, sample_id: str, epoch: int
) -> Path:
    """Copy native logs/observed artifacts to logs/artifacts/<eval_id>/<sample_id>/<epoch>/ (§5.1.4)."""
    dest = dest_root / "artifacts" / eval_id / str(sample_id) / str(epoch)
    dest.mkdir(parents=True, exist_ok=True)
    for p in paths:
        if p is None or not Path(p).exists():
            continue
        p = Path(p)
        if p.is_dir():
            shutil.copytree(p, dest / p.name, dirs_exist_ok=True)
        else:
            shutil.copy2(p, dest / p.name)
    return dest
