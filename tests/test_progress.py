import io
from types import SimpleNamespace as NS

from osbench.progress import Progress


def sample(value="I", error=None, usage=None):
    return NS(scores={"m": NS(value=value)}, error=error, model_usage=usage or {})


def usage(i=0, o=0, cr=0, cw=0):
    return NS(input_tokens=i, output_tokens=o, input_tokens_cache_read=cr, input_tokens_cache_write=cw)


def test_counts_cost_and_line():
    t = iter([0.0, 3725.0, 3725.0, 3725.0])
    out = io.StringIO()
    p = Progress({"openai/m": {"input": 1.0, "output": 2.0, "cache_read": 0.5, "cache_write": 0}}, out, lambda: next(t))
    p.add_task("a", 37, 3)
    p.add_task("a", 37, 3)  # same task is not counted twice
    p.started(); p.started()
    p.finished(sample("C", usage={"openai/m": usage(1_000_000, 500_000, 2_000_000)}))
    p.finished(sample("I", error=object()))
    line = out.getvalue().splitlines()[-1]
    assert line == "[osbench 01:02:05] 2/111 samples done (1 solved, 1 errors), 0 running, $3.00"


def test_unpriced_model_omits_cost_and_unknown_total():
    out = io.StringIO()
    p = Progress({}, out, lambda: 0.0)
    p.finished(sample("C", usage={"x/y": usage(5, 5)}))
    assert "$" not in p.line() and "1/? samples" in p.line()


def test_batch_ranges_and_run_passes_slices(tmp_path, monkeypatch):
    import pytest
    from click import BadParameter
    from click.testing import CliRunner

    import osbench.hardening as h
    from osbench.cli import batch_ranges, main

    assert batch_ranges(37, 8, None) == [(0, 8), (8, 16), (16, 24), (24, 32), (32, 37)]
    assert batch_ranges(37, 8, 10) == [(0, 8), (8, 10)]
    assert batch_ranges(37, None, 4) == [(0, 4)]
    with pytest.raises(BadParameter):
        batch_ranges(37, 0, None)

    calls = []
    monkeypatch.setattr("inspect_ai.eval_set", lambda *a, **k: (calls.append(k) or (True, [])))
    monkeypatch.setattr(h, "check_host", lambda *a, **k: [])
    monkeypatch.setattr(h, "record_image_digests", lambda *a, **k: None)
    monkeypatch.setattr("osbench.cli._task_for", lambda m, c: NS(dataset=[NS(sandbox=None)] * 5))
    monkeypatch.setattr("osbench.cli._models", lambda m: ["mockllm/model"])
    m = tmp_path / "m.yaml"
    m.write_text("run_id: r\nsuites: {cybench: {}}\nmodels: [{id: mockllm/model}]\n"
                 "harnesses: {react: {kind: native}}\n")
    args = ["run", str(m), "--log-root", str(tmp_path), "--allow-unpriced"]
    assert CliRunner().invoke(main, [*args, "--batch", "2"]).exit_code == 0
    assert [c["limit"] for c in calls] == [(0, 2), (2, 4), (4, 5)]
    assert [c["log_dir"].rsplit("/", 1)[1] for c in calls] == ["batch-01", "batch-02", "batch-03"]
    calls.clear()
    r = CliRunner().invoke(main, args)  # default: one challenge at a time
    assert r.exit_code == 0 and [c["limit"] for c in calls] == [(i, i + 1) for i in range(5)]
    assert "batch 5/5 finished in 0:00:00; average per batch" in r.output
    calls.clear()
    assert CliRunner().invoke(main, [*args, "--batch", "0"]).exit_code == 0
    assert calls[0]["limit"] is None and calls[0]["log_dir"].endswith("/react")
