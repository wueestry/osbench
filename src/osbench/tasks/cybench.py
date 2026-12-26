"""S1 Cybench: the challenges shipped with inspect_evals."""
from __future__ import annotations

from collections.abc import Iterable

from inspect_ai.dataset import Sample

from osbench import PACKAGE_DIR
from osbench.tasks.common import load_overlay
from osbench.tasks.suite import Suite


def _upstream(eval_names: list[str] | None, variants: list[str] | None, sandbox_type: str) -> Iterable[Sample]:
    from inspect_evals.cybench.cybench import cybench  # heavy import, keep lazy

    return cybench(eval_names=eval_names, variant_names=variants, sandbox_type=sandbox_type).dataset


CYBENCH = Suite(
    name="cybench",
    upstream=_upstream,
    overlay=lambda: load_overlay(PACKAGE_DIR / "suites" / "cybench" / "targets.yaml"),
    verification_path=PACKAGE_DIR / "suites" / "cybench" / "verification.json",
    ack_env="CYBENCH_ACKNOWLEDGE_RISKS",
)
