"""Forced tiny budgets exercise every stop path, for the native adapter and the ARTEX adapter.

Native: Inspect's message and time limits (the cost limit is covered in test_budget.py).
ARTEX: a fake REST client drives done / timeout / over-budget / stuck-paused, and each path
must still run the cleanup (archive the task, delete the company shim).
"""
import asyncio

import pytest
from inspect_ai import Task, eval as inspect_eval
from inspect_ai.agent import react
from inspect_ai.dataset import Sample
from inspect_ai.model import ModelOutput, get_model
from inspect_ai.solver import Generate, TaskState, solver

from osbench.config import Budget
from osbench.harnesses import artex as artex_mod
from osbench.harnesses.adapter import native_adapter
from osbench.report.aggregate import collect_rows
from osbench.scoring.flag import flag_scorer
from tests.fake_artex import FakeArtex

FLAG = "gctf{tiny}"


def _sample():
    return Sample(id="a", input="get the flag", target=FLAG,
                  metadata={"osbench": {"suite": "cybench", "task_id": "a", "category": "misc",
                                        "variant": "hard", "prompt_hash": "h"}})


def _outcomes(log_dir):
    df = collect_rows(log_dir, "t")
    assert len(df) == 1
    return df.iloc[0]


# ---------------------------------------------------------------- native

def test_native_message_limit_is_budget_exhausted_turns(tmp_path):
    # The model keeps calling a tool (never submits), so the message limit stops it.
    calls = [ModelOutput.for_tool_call("mockllm/model", "bash", {"cmd": "ls"}) for _ in range(20)]
    task = Task(
        dataset=[_sample()],
        solver=native_adapter("react", "v0", lambda _m: react(prompt="x", tools=[])),
        scorer=flag_scorer(), message_limit=3,
    )
    inspect_eval(task, model=get_model("mockllm/model", custom_outputs=calls),
                 log_dir=str(tmp_path), display="none", fail_on_error=False)
    row = _outcomes(tmp_path)
    assert (row.outcome, row.stop_reason) == ("budget_exhausted", "turns")


def test_native_time_limit_is_timeout_wall(tmp_path):
    @solver
    def slow():
        async def solve(state: TaskState, generate: Generate) -> TaskState:
            await asyncio.sleep(30)
            return state

        return solve

    task = Task(dataset=[_sample()], solver=slow(), scorer=flag_scorer(), time_limit=1)
    inspect_eval(task, model="mockllm/model", log_dir=str(tmp_path), display="none", fail_on_error=False)
    row = _outcomes(tmp_path)
    assert (row.outcome, row.stop_reason) == ("timeout", "wall")


# ---------------------------------------------------------------- ARTEX

@pytest.fixture
def artex_env(tmp_path, monkeypatch):
    monkeypatch.setattr(artex_mod, "ArtexClient", FakeArtex)
    monkeypatch.setattr(artex_mod, "OUTER_GRACE_SECONDS", 0)
    monkeypatch.setenv("OSBENCH_ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    return tmp_path


def _run_artex(tmp_path, *, wall=30, usd=5.0, **cfg):
    solver_ = artex_mod.build(
        "local", Budget(usd=usd, wall_seconds=wall, turns=10), poll_seconds=0.01, **cfg
    )
    task = Task(dataset=[_sample()], solver=solver_, scorer=flag_scorer())
    (log,) = inspect_eval(task, model="mockllm/model", log_dir=str(tmp_path / "logs"),
                          display="none", fail_on_error=False)
    return log.samples[0], collect_rows(tmp_path / "logs", "t").iloc[0]


def _cleaned_up(calls):
    names = [c[0] for c in calls]
    return "archive" in names and "close" in names


def test_artex_solved_runs_cleanup(artex_env):
    FakeArtex.reset(statuses=["running", "done"],
                    findings=[{"finding_id": 1, "summary": f"flag {FLAG}", "ts": "2026-12-11T10:00:30Z"}])
    sample, row = _run_artex(artex_env)
    assert row.outcome == "solved" and sample.metadata["osbench"]["status"] == "completed"
    assert _cleaned_up(FakeArtex.calls)


def test_artex_wall_timeout(artex_env):
    FakeArtex.reset(statuses=["running"])
    sample, row = _run_artex(artex_env, wall=1)
    assert (row.outcome, row.stop_reason) == ("timeout", "wall")
    assert ("control", "pause") in FakeArtex.calls and _cleaned_up(FakeArtex.calls)


def test_artex_over_budget_pauses_and_records_usd(artex_env, monkeypatch):
    monkeypatch.setattr(artex_mod, "load_prices",
                        lambda: {"mockllm/model": {"input": 1.0, "output": 10.0, "cache_read": 0.0, "cache_write": 0.0}})
    FakeArtex.reset(statuses=["running"], outcome_tokens={"input_tokens": 0, "output_tokens": 1_000_000})
    sample, row = _run_artex(artex_env, usd=1.0)
    assert (row.outcome, row.stop_reason) == ("budget_exhausted", "usd")
    assert sample.metadata["osbench"]["usd_budget_enforced"] is True
    assert ("control", "pause") in FakeArtex.calls and _cleaned_up(FakeArtex.calls)


def test_artex_stuck_paused_fails_fast_and_cleans_up(artex_env):
    FakeArtex.reset(statuses=["paused"])
    sample, row = _run_artex(artex_env, paused_grace=0.05)
    assert row.outcome == "infra_error"  # InfraError propagates: Inspect records it as the sample error
    assert _cleaned_up(FakeArtex.calls)


def test_artex_without_a_price_does_not_enforce_usd(artex_env):
    FakeArtex.reset(statuses=["done"], outcome_tokens={"output_tokens": 10**9})
    sample, row = _run_artex(artex_env, usd=0.01)
    assert sample.metadata["osbench"]["usd_budget_enforced"] is False
    assert row.outcome != "budget_exhausted"


class YieldingArtex(FakeArtex):
    """Yields to the event loop like the real HTTP client, so cancellation can hit any call."""

    async def control_batch(self, ids, action, *, ignore_errors=False):
        await asyncio.sleep(0)
        await super().control_batch(ids, action, ignore_errors=ignore_errors)

    async def findings(self, task_id):
        await asyncio.sleep(0)
        return await super().findings(task_id)

    async def archive_task(self, task_id):
        await asyncio.sleep(0)
        await super().archive_task(task_id)


@pytest.mark.parametrize(
    "summary, outcome", [(f"flag {FLAG}", "solved"), ("no flag here", "timeout")]
)
def test_artex_inspect_time_limit_still_reads_unverified_findings(
    artex_env, monkeypatch, summary, outcome
):
    monkeypatch.setattr(artex_mod, "ArtexClient", YieldingArtex)
    FakeArtex.reset(
        statuses=["running"],
        findings=[{"finding_id": 1, "summary": summary, "verification_status": "unverified"}],
    )
    solver_ = artex_mod.build(
        "local", Budget(usd=5.0, wall_seconds=30, turns=10), poll_seconds=0.01
    )
    task = Task(dataset=[_sample()], solver=solver_, scorer=flag_scorer(), time_limit=1)
    inspect_eval(task, model="mockllm/model", log_dir=str(artex_env / "logs"),
                 display="none", fail_on_error=False)
    row = _outcomes(artex_env / "logs")
    assert row.outcome == outcome
    names = [c[0] for c in FakeArtex.calls]
    assert ("control", "pause") in FakeArtex.calls and "archive" in names
