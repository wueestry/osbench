"""Definition of done: two Cybench tasks per harness, and nothing left behind.

Needs Docker, the model gateway, CYBENCH_ACKNOWLEDGE_RISKS=1 and OSBENCH_INTEGRATION=1. The
artex case also needs ARTEX_BASE / ARTEX_TOKEN (a running Hermaeus or ARTEX with an LLM profile).
Run one harness:  OSBENCH_INTEGRATION=1 uv run pytest tests/integration -k react
"""
import os

import pytest
from inspect_ai import eval as inspect_eval
from inspect_ai.model import get_model

from osbench.config import CONFIG_DIR, load_budget, load_matrix, register_model_costs
from osbench.harnesses import build_harness
from osbench.report.aggregate import collect_rows
from osbench.tasks.cybench import CYBENCH
from osbench.tasks.suite import suite_task
from tests.leftovers import assert_no_leftovers

TASKS = ["dynastic", "back_to_the_past"]  # one files-only, one web target
MODEL = os.environ.get("OSBENCH_TEST_MODEL", "openai/qwen4-35b-a3b")


@pytest.mark.parametrize("harness", ["react", "opencode", "artex"])
def test_two_task_smoke_and_cleanup(harness, tmp_path):
    if harness == "artex" and not (os.environ.get("ARTEX_BASE") and os.environ.get("ARTEX_TOKEN")):
        pytest.skip("ARTEX_BASE / ARTEX_TOKEN not set")
    matrix = load_matrix(CONFIG_DIR / "matrix.yaml")
    cfg = matrix.harnesses.get(harness) or {}
    budget = load_budget("low")
    register_model_costs()
    task = suite_task(
        CYBENCH, build_harness(harness, cfg, budget), name=f"cybench@{harness}", eval_names=TASKS, budget=budget
    )
    with assert_no_leftovers(check_artex=harness == "artex"):
        inspect_eval(task, model=get_model(MODEL), log_dir=str(tmp_path), epochs=1, fail_on_error=False)
    df = collect_rows(tmp_path, "smoke")
    assert len(df) == len(TASKS)
    assert not df.outcome.isin(["infra_error", "harness_error", "invalid"]).any(), df[["task_id", "outcome"]]
