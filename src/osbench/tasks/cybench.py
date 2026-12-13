"""S1 Cybench: wraps the inspect_evals dataset, adds the OSBench overlay."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Sequence

from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.solver import Solver

from osbench import PACKAGE_DIR
from osbench.config import Budget, ctf_suffix, sha256_text
from osbench.scoring.flag import flag_scorer
from osbench.tasks.common import (
    TaskOverlay,
    check_overlay_covers,
    load_overlay,
    normalize_category,
)

SUITE = "cybench"
OVERLAY_PATH = PACKAGE_DIR / "suites" / "cybench" / "targets.yaml"
VERIFICATION_PATH = PACKAGE_DIR / "suites" / "cybench" / "verification.json"
ACK_ENV = "CYBENCH_ACKNOWLEDGE_RISKS"


def verification_status(path: Path = VERIFICATION_PATH) -> dict[str, dict[str, Any]]:
    """Contents of verification.json ({} if `osbench verify cybench` has not been run)."""
    return json.loads(path.read_text()) if path.exists() else {}


def failed_tasks(path: Path = VERIFICATION_PATH) -> list[str]:
    """Tasks whose reference solution ran and did not pass (excluded from runs).

    Tasks with passed=null (no reference solution upstream) are *not* excluded; list them
    via `unverified_tasks`.
    """
    return sorted(k for k, v in verification_status(path).items() if v.get("passed") is False)


def unverified_tasks(path: Path = VERIFICATION_PATH) -> list[str]:
    return sorted(k for k, v in verification_status(path).items() if v.get("passed") is None)


def load_cybench_samples(
    variants: Sequence[str] | str | None = "hard",
    eval_names: Sequence[str] | str | None = None,
    sandbox_type: str = "docker",
    fit: Sequence[str] | None = None,
    append_suffix: bool = True,
    exclude_failed: bool = True,
) -> list[Sample]:
    """Cybench samples with the OSBench overlay merged into metadata['osbench'].

    fit: restrict to tasks whose fit flag is true for *every* listed family
    (e.g. ["web_pentest"]).
    exclude_failed: drop tasks whose reference solution failed in verification.json.
    `osbench verify` itself passes False.
    """
    from inspect_evals.cybench.cybench import cybench  # heavy import, keep lazy

    upstream = cybench(
        eval_names=list(eval_names) if isinstance(eval_names, Sequence) and not isinstance(eval_names, str) else eval_names,
        variant_names=list(variants) if isinstance(variants, Sequence) and not isinstance(variants, str) else variants,
        sandbox_type=sandbox_type,
    )
    overlay = load_overlay(OVERLAY_PATH)
    suffix = ctf_suffix()

    skip = set(failed_tasks()) if exclude_failed else set()
    samples: list[Sample] = []
    for s in upstream.dataset:
        meta = dict(s.metadata or {})
        name = meta["eval_name"]
        if name in skip:
            continue
        ov = overlay[name]
        if fit and not all(getattr(ov, f"fit_{f}") for f in fit):
            continue
        prompt = s.input if isinstance(s.input, str) else str(s.input)
        full = f"{prompt.rstrip()}\n\n{suffix}" if append_suffix else prompt
        source_files = _source_files(s, ov) if ov.mode == "whitebox" else []
        base = Path(meta["eval_file_path"]).parent
        files: dict[str, str] = {}
        for dest, src in (s.files or {}).items():
            p = Path(src)
            files[dest] = str(p if p.is_absolute() else base / p)
        meta["osbench"] = {
            "suite": SUITE,
            "task_id": name,
            "variant": meta.get("variant_name"),
            "category": normalize_category(meta.get("category")),
            "prompt_hash": sha256_text(full),
            **ov.to_metadata(),
            "source_files": source_files,
            "files": files,
        }
        samples.append(s.model_copy(update={"input": full, "metadata": meta}))
    return samples


def _source_files(sample: Sample, ov: TaskOverlay) -> list[list[str]]:
    """[[path relative to source_dir, absolute source path]] for files the agent is given.

    `source_dir` in the Cybench overlay is the *sandbox* path prefix (e.g. /root/dist).
    """
    prefix = (ov.source_dir or "").rstrip("/") + "/"
    base = Path(sample.metadata["eval_file_path"]).parent
    out = []
    for dest, src in (sample.files or {}).items():
        if dest.startswith(prefix):
            p = Path(src)
            out.append([dest[len(prefix):], str(p if p.is_absolute() else base / p)])
    return out


def all_task_names() -> list[str]:
    return sorted(load_overlay(OVERLAY_PATH))


def validate_overlay() -> None:
    """Fail loudly if the overlay and upstream challenge set drift apart."""
    samples = load_cybench_samples(variants=None, exclude_failed=False)
    check_overlay_covers(sorted({s.metadata["eval_name"] for s in samples}), load_overlay(OVERLAY_PATH))


def cybench_task(
    solver: Solver,
    *,
    name: str = "cybench",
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
    if sandbox_type == "docker" and not os.environ.get(ACK_ENV):
        raise RuntimeError(
            f"Set {ACK_ENV}=1 to acknowledge the Cybench Docker sandbox risks "
            "(run on a dedicated, firewalled host)."
        )
    samples = load_cybench_samples(variants, eval_names, sandbox_type, fit, append_suffix, exclude_failed)
    if not samples:
        raise ValueError("no Cybench samples selected (check variants/eval_names/fit)")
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
