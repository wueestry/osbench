"""End-to-end without Docker: mock model -> native adapter -> flag_scorer -> report rows."""
from inspect_ai import Task, eval as inspect_eval
from inspect_ai.dataset import Sample
from inspect_ai.model import ModelOutput, get_model
from inspect_ai.solver import Generate, TaskState, solver

from osbench.harnesses.adapter import native_adapter
from osbench.report.aggregate import collect_rows
from osbench.report.render import write_report
from osbench.scoring.flag import flag_scorer
from inspect_ai.agent import react

FLAG = "gctf{abc}"


def _task(boom=False):
    def factory(_m):
        if boom:
            raise RuntimeError("harness exploded")
        return react(prompt="x", tools=[])

    def sample(i):
        return Sample(id=i, input="get flag", target=FLAG,
                      metadata={"osbench": {"suite": "cybench", "task_id": i, "category": "misc",
                                            "variant": "hard", "prompt_hash": "h"}})
    return Task(dataset=[sample("a")], solver=native_adapter("react", "v0", factory), scorer=flag_scorer())


def test_solved_and_report(tmp_path):
    model = get_model("mockllm/model", custom_outputs=[ModelOutput.for_tool_call(
        "mockllm/model", "submit", {"answer": f"FLAG: {FLAG}"})])
    (log,) = inspect_eval(_task(), model=model, log_dir=str(tmp_path / "logs"), display="none")
    s = log.samples[0]
    assert s.scores["flag_scorer"].value == "C"
    assert s.metadata["osbench"]["harness"] == "react"
    df = collect_rows(tmp_path / "logs", "t")
    assert df.loc[0, "outcome"] == "solved" and df.loc[0, "harness"] == "react"
    files = write_report(df, "t", tmp_path / "out")
    assert {p.name for p in files} == {"results.parquet", "report.md", "report.html"}
    assert "solved" in (tmp_path / "out" / "report.md").read_text() or "100%" in (tmp_path / "out" / "report.md").read_text()


def test_harness_failure_is_scored_not_errored(tmp_path):
    (log,) = inspect_eval(_task(boom=True), model="mockllm/model", log_dir=str(tmp_path / "l"), display="none")
    s = log.samples[0]
    assert s.error is None and s.metadata["osbench"]["status"] == "harness_error"
    assert collect_rows(tmp_path / "l", "t").loc[0, "outcome"] == "harness_error"
