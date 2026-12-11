"""USD budget enforcement (#14): price table -> Inspect cost limit, ARTEX spend check, stop reasons."""
import pytest
from inspect_ai import Task, eval as inspect_eval
from inspect_ai.dataset import Sample
from inspect_ai.model import ModelOutput, ModelUsage, get_model
from inspect_ai.scorer import includes
from inspect_ai.solver import Generate, TaskState, solver

from osbench.config import inspect_model_costs, register_model_costs, unpriced_models
from osbench.harnesses.artex import outcome_cost, task_status
from osbench.report.aggregate import classify

PRICES = {
    "openai/priced": {"input": 1.0, "output": 2.0, "cache_read": 0.5, "cache_write": 0.0},
    "openai/zero": {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0},
}


def test_zero_prices_are_not_enforceable():
    costs = inspect_model_costs(PRICES)
    assert set(costs) == {"openai/priced"}
    assert costs["openai/priced"].output == 2.0 and costs["openai/priced"].input_cache_read == 0.5
    assert unpriced_models(["openai/priced", "openai/zero", "openai/missing"], PRICES) == [
        "openai/zero", "openai/missing"
    ]


def test_repo_prices_cover_the_matrix_models():
    import yaml
    from osbench.config import CONFIG_DIR

    models = [m["id"] for m in yaml.safe_load((CONFIG_DIR / "matrix.yaml").read_text())["models"]]
    assert unpriced_models(models) == []


class _S:
    def __init__(self, limit=None, error=None):
        self.error = error
        self.limit = type("L", (), {"type": limit})() if limit else None


def test_classify_usd_limit():
    assert classify(_S("cost"), False, False, "completed") == ("budget_exhausted", "usd")
    assert classify(_S(), False, False, "budget_exhausted", "usd") == ("budget_exhausted", "usd")
    assert classify(_S(), False, False, "budget_exhausted") == ("budget_exhausted", "turns")
    assert classify(_S(), True, False, "budget_exhausted", "usd")[0] == "solved"


def test_inspect_cost_limit_stops_a_sample():
    """The real Inspect limit trips when the price table makes one call exceed the cap."""

    @solver
    def loop():
        async def solve(state: TaskState, generate: Generate) -> TaskState:
            for _ in range(5):
                state = await generate(state)
            return state

        return solve

    assert register_model_costs({"mockllm/model": {"input": 1, "output": 10}}) == ["mockllm/model"]
    out = [
        ModelOutput.from_content("mockllm/model", "x")
        for _ in range(5)
    ]
    for o in out:
        o.usage = ModelUsage(input_tokens=0, output_tokens=1_000_000, total_tokens=1_000_000)
    task = Task(dataset=[Sample(input="hi", target="x")], solver=loop(), scorer=includes(), cost_limit=5.0)
    (log,) = inspect_eval(
        task, model=get_model("mockllm/model", custom_outputs=out),
        display="none", fail_on_error=False,
    )
    sample = log.samples[0]
    assert sample.limit is not None and sample.limit.type == "cost"
    assert classify(sample, False, False, "completed") == ("budget_exhausted", "usd")


def test_artex_spend_and_status():
    outcome = {"tokens": {"input_tokens": 1_000_000, "output_tokens": 500_000, "cache_read_tokens": 400_000}}
    price = {"input": 1.0, "output": 2.0, "cache_read": 0.5, "cache_write": 0.0}
    # input is net of the 400k cache reads: 0.6M*1 + 0.5M*2 + 0.4M*0.5
    assert outcome_cost(outcome, price) == pytest.approx(0.6 + 1.0 + 0.2)
    assert outcome_cost(outcome, None) is None
    assert task_status("running", over_budget=True) == "budget_exhausted"
    assert task_status("running", timed_out=True) == "timeout"
