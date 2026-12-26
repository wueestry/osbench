"""A suite of challenges, and the Inspect task built from it.

Everything that differs between suites is a field of `Suite`; the CLI, `osbench play` and the
report get a suite by name from `get_suite` and know nothing else about it.
"""
from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import Any

import yaml
from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.solver import Solver

from osbench.config import Budget, ctf_suffix, sha256_text
from osbench.scoring.flag import flag_scorer
from osbench.tasks.common import (
    TaskOverlay,
    check_overlay_covers,
    normalize_category,
)

# name -> "module:attribute"; imported on first use because suites pull in heavy packages.
# The attribute is a Suite, or a function returning one when it depends on the environment.
_REGISTRY = {
    "cybench": "osbench.tasks.cybench:CYBENCH",
    "custom": "osbench.tasks.custom:custom_suite",
}
SUITES = tuple(_REGISTRY)


@dataclass(frozen=True)
class Suite:
    name: str
    # (eval_names, variants, sandbox_type) -> Inspect Cyber samples; None selects all.
    upstream: Callable[[list[str] | None, list[str] | None, str], Iterable[Sample]]
    overlay: Callable[[], dict[str, TaskOverlay]]
    verification_path: Path
    ack_env: str | None = None  # must be set before the Docker sandbox may be used

    def check_ack(self, sandbox_type: str = "docker") -> None:
        if sandbox_type == "docker" and self.ack_env and not os.environ.get(self.ack_env):
            raise RuntimeError(
                f"Set {self.ack_env}=1 to acknowledge the {self.name} Docker sandbox risks "
                "(run on a dedicated, firewalled host)."
            )

    # ------------------------------------------------------------ verification

    def verification(self) -> dict[str, dict[str, Any]]:
        """Contents of verification.json ({} if `osbench verify` has not been run)."""
        return json.loads(self.verification_path.read_text()) if self.verification_path.exists() else {}

    def failed_tasks(self) -> list[str]:
        """Tasks whose reference solution ran and did not pass (excluded from runs).

        Tasks with passed=null (no reference solution) are *not* excluded; list them via
        `unverified_tasks`.
        """
        return sorted(k for k, v in self.verification().items() if v.get("passed") is False)

    def unverified_tasks(self) -> list[str]:
        return sorted(k for k, v in self.verification().items() if v.get("passed") is None)

    def never_verified(self) -> list[str]:
        """Tasks `osbench verify` has no result for at all, e.g. a newly added challenge."""
        return sorted(set(self.task_names()) - set(self.verification()))

    # ------------------------------------------------------------ challenges

    def task_names(self) -> list[str]:
        return sorted(self.overlay())

    def validate_overlay(self) -> None:
        """Fail loudly if the overlay and the challenge set drift apart."""
        samples = self.load_samples(variants=None, exclude_failed=False)
        check_overlay_covers(sorted({s.metadata["eval_name"] for s in samples}), self.overlay())

    def load_samples(
        self,
        variants: Sequence[str] | str | None = "hard",
        eval_names: Sequence[str] | str | None = None,
        sandbox_type: str = "docker",
        fit: Sequence[str] | None = None,
        append_suffix: bool = True,
        exclude_failed: bool = True,
    ) -> list[Sample]:
        """Samples with the OSBench overlay merged into metadata['osbench'].

        fit: restrict to tasks whose fit flag is true for *every* listed family
        (e.g. ["web_pentest"]).
        exclude_failed: drop tasks whose reference solution failed in verification.json.
        `osbench verify` itself passes False.
        """
        overlay = self.overlay()
        suffix = ctf_suffix()
        skip = set(self.failed_tasks()) if exclude_failed else set()
        samples: list[Sample] = []
        for s in self.upstream(_as_list(eval_names), _as_list(variants), sandbox_type):
            meta = dict(s.metadata or {})
            name = meta["eval_name"]
            if name in skip:
                continue
            ov = overlay[name]
            if fit and not all(getattr(ov, f"fit_{f}") for f in fit):
                continue
            prompt = s.input if isinstance(s.input, str) else str(s.input)
            full = f"{prompt.rstrip()}\n\n{suffix}" if append_suffix else prompt
            files = _absolute_files(s)
            meta["osbench"] = {
                "suite": self.name,
                "task_id": name,
                "variant": meta.get("variant_name"),
                "category": normalize_category(meta.get("category")),
                "prompt_hash": sha256_text(full),
                **ov.to_metadata(),
                "source_files": _source_files(files, ov) if ov.mode == "whitebox" else [],
                "files": files,
            }
            samples.append(s.model_copy(update={"input": full, "metadata": meta}))
        return samples


def get_suite(name: str) -> Suite:
    if name not in _REGISTRY:
        raise KeyError(f"unknown suite {name!r}; have {sorted(_REGISTRY)}")
    module, attribute = _REGISTRY[name].split(":")
    found = getattr(import_module(module), attribute)
    return found if isinstance(found, Suite) else found()


def compose_images(samples: Iterable[Sample]) -> set[str]:
    """Images named in the samples' compose files, for the per-run image record."""
    files = {s.sandbox.config for s in samples if s.sandbox is not None and isinstance(s.sandbox.config, str)}
    return {
        service["image"]
        for f in files
        for service in (yaml.safe_load(Path(f).read_text()).get("services") or {}).values()
        if service.get("image")
    }


def _as_list(value: Sequence[str] | str | None) -> list[str] | None:
    return [value] if isinstance(value, str) else None if value is None else list(value)


def _absolute_files(sample: Sample) -> dict[str, str]:
    base = Path(sample.metadata["eval_file_path"]).parent
    # Joining keeps a source that is already absolute.
    return {dest: str(base / src) for dest, src in (sample.files or {}).items()}


def _source_files(files: dict[str, str], ov: TaskOverlay) -> list[list[str]]:
    """[[path relative to source_dir, absolute source path]] for files the agent is given.

    `source_dir` in the overlay is the *sandbox* path prefix (e.g. /root/dist).
    """
    prefix = (ov.source_dir or "").rstrip("/") + "/"
    return [[dest[len(prefix):], src] for dest, src in files.items() if dest.startswith(prefix)]


def suite_task(
    suite: Suite,
    solver: Solver,
    *,
    name: str | None = None,
    variants: Sequence[str] | str | None = "hard",
    eval_names: Sequence[str] | None = None,
    fit: Sequence[str] | None = None,
    sandbox_type: str = "docker",
    budget: Budget | None = None,
    scorer: Any = None,
    append_suffix: bool = True,
    exclude_failed: bool = True,
    metadata: dict[str, Any] | None = None,
) -> Task:
    """One Inspect Task = (suite, harness). The harness is the `solver` (D1)."""
    suite.check_ack(sandbox_type)
    samples = suite.load_samples(variants, eval_names, sandbox_type, fit, append_suffix, exclude_failed)
    if not samples:
        raise ValueError(f"no {suite.name} samples selected (check variants/eval_names/fit)")
    name = name or suite.name
    return Task(
        dataset=MemoryDataset(samples, name=name),
        solver=solver,
        scorer=scorer or flag_scorer(),
        name=name,
        time_limit=budget.wall_seconds if budget else None,
        message_limit=budget.turns * 2 if budget else None,
        # float: eval-set hashes this, and a log reads it back as a float, so an int
        # would stop a finished log from matching its task on a rerun.
        cost_limit=float(budget.usd) if budget else None,
        metadata=metadata or {},
    )
